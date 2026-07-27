"""Text parsing: hashtags, mentions, URLs and Telegram-style rich-text entities.

Rich text is stored as *plain text plus entity ranges* — never HTML (see ARCHITECTURE D9).
The offsets are UTF-16 code-unit offsets, matching what JavaScript's ``String.length``
reports, so a client can apply them directly without re-encoding. Getting this wrong is the
classic bug where an emoji shifts every subsequent bold range.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# Hashtags: letters (any script, so Persian works), digits and underscore.
HASHTAG_RE = re.compile(
    r"(?:^|(?<=[\s\u200c(（\[،,.!?؟:;]))#([\w\u0600-\u06FF][\w\u0600-\u06FF_]{0,63})"
)
MENTION_RE = re.compile(r"(?:^|(?<=[\s\u200c(（\[،,.!?؟:;]))@([A-Za-z0-9_.]{2,30})")
URL_RE = re.compile(r"https?://[^\s<>\"'）)\]]+", re.IGNORECASE)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]{2,}")
COMMAND_RE = re.compile(r"^/([a-z0-9_]{1,32})(?:@([A-Za-z0-9_]{2,32}))?(?:\s|$)")

MAX_ENTITIES = 200

# Markdown-ish inline markers, longest first so ``**`` wins over ``*``.
_MARKERS: tuple[tuple[str, str], ...] = (
    ("```", "pre"),
    ("**", "bold"),
    ("__", "italic"),
    ("~~", "strike"),
    ("||", "spoiler"),
    ("`", "code"),
)


def utf16_len(value: str) -> int:
    """Length in UTF-16 code units — what a JavaScript client sees."""
    return len(value.encode("utf-16-le")) // 2


def _utf16_offset(text: str, char_index: int) -> int:
    return utf16_len(text[:char_index])


def extract_hashtags(text: str) -> list[str]:
    """Unique, casefolded, order-preserving hashtags without the leading ``#``."""
    seen: dict[str, None] = {}
    for match in HASHTAG_RE.finditer(text):
        tag = normalize_hashtag(match.group(1))
        if tag:
            seen.setdefault(tag, None)
    return list(seen)


def normalize_hashtag(tag: str) -> str:
    """Casefold and NFKC-normalise so ``#Photo``, ``#photo`` and ``#ｐｈｏｔｏ`` unify."""
    normalized = unicodedata.normalize("NFKC", tag).casefold().strip("_")
    return normalized[:64]


def extract_mentions(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for match in MENTION_RE.finditer(text):
        seen.setdefault(match.group(1).lower().rstrip("."), None)
    return list(seen)


def extract_urls(text: str) -> list[str]:
    return [match.group(0).rstrip(".,;:!?") for match in URL_RE.finditer(text)]


def parse_command(text: str) -> tuple[str, str | None] | None:
    """Parse a leading bot command, returning ``(command, bot_username | None)``."""
    match = COMMAND_RE.match(text.strip())
    if not match:
        return None
    return match.group(1), match.group(2)


def auto_entities(text: str) -> list[dict[str, Any]]:
    """Derive hashtag / mention / url / email entities with UTF-16 offsets.

    These are computed server-side so every client renders the same links, and so the
    search indexer and the notification fan-out agree about who was mentioned.
    """
    entities: list[dict[str, Any]] = []
    patterns: tuple[tuple[re.Pattern[str], str], ...] = (
        (HASHTAG_RE, "hashtag"),
        (MENTION_RE, "mention"),
        (URL_RE, "url"),
        (EMAIL_RE, "email"),
    )
    for pattern, kind in patterns:
        for match in pattern.finditer(text):
            # Hashtag and mention patterns also match a leading delimiter, so anchor on group 1 —
            # then step back one character so the entity covers the ``#`` or ``@`` itself. Clients
            # highlight the whole token, exactly as Telegram does.
            if kind in ("hashtag", "mention"):
                start_char = max(0, match.start(1) - 1)
                end_char = match.end(1)
            else:
                start_char = match.start()
                end_char = match.end()
            offset = _utf16_offset(text, start_char)
            length = utf16_len(text[start_char:end_char])
            if length == 0:
                continue
            entity: dict[str, Any] = {"type": kind, "offset": offset, "length": length}
            if kind == "url":
                entity["url"] = text[start_char:end_char].rstrip(".,;:!?")
                entity["length"] = utf16_len(entity["url"])
            entities.append(entity)

    entities.sort(key=lambda item: (item["offset"], item["length"]))
    return entities[:MAX_ENTITIES]


def parse_markdown_entities(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Convert inline markdown markers into plain text plus entity ranges.

    ``"a **bold** word"`` becomes ``("a bold word", [{type: bold, offset: 2, length: 4}])``.
    Markers are consumed left to right; an unmatched marker is left as literal text, which
    is what users expect when they type an asterisk on purpose.
    """
    out_chars: list[str] = []
    entities: list[dict[str, Any]] = []
    index = 0
    length = len(text)

    while index < length:
        matched = False
        for marker, kind in _MARKERS:
            if not text.startswith(marker, index):
                continue
            close = text.find(marker, index + len(marker))
            if close == -1:
                continue
            inner = text[index + len(marker) : close]
            if not inner:
                continue
            offset = utf16_len("".join(out_chars))
            out_chars.append(inner)
            entities.append({"type": kind, "offset": offset, "length": utf16_len(inner)})
            index = close + len(marker)
            matched = True
            break
        if not matched:
            out_chars.append(text[index])
            index += 1

    plain = "".join(out_chars)
    entities.extend(auto_entities(plain))
    entities.sort(key=lambda item: (item["offset"], item["length"]))
    return plain, entities[:MAX_ENTITIES]


def slugify(value: str, max_length: int = 64) -> str:
    """URL slug that keeps Persian intact instead of stripping it to nothing."""
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    normalized = re.sub(r"[^\w\u0600-\u06FF]+", "-", normalized)
    return normalized.strip("-")[:max_length] or "untitled"


def truncate(value: str, limit: int, suffix: str = "…") -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - len(suffix))].rstrip() + suffix


def strip_control_chars(value: str) -> str:
    """Remove control characters but keep newline, tab and the ZWNJ Persian needs."""
    keep = {"\n", "\t", "\u200c"}
    return "".join(ch for ch in value if ch in keep or unicodedata.category(ch)[0] != "C")


def contains_any(text: str, needles: list[str]) -> str | None:
    """Case-insensitive keyword filter. Returns the first match, or ``None``."""
    lowered = text.casefold()
    for needle in needles:
        candidate = needle.casefold().strip()
        if candidate and candidate in lowered:
            return needle
    return None
