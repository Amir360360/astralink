"""Keyset (cursor) pagination.

``OFFSET 100000`` forces PostgreSQL to walk and discard 100 000 rows. Keyset pagination
instead says "give me the next 20 rows *after this sort tuple*", which is an index seek
regardless of depth. The cost of a page never grows with how deep you are.

The cursor is an opaque base64url blob so clients cannot construct one by hand and we stay
free to change the sort tuple without breaking them. It is *not* encrypted — it holds no
secret, only a position — but it is HMAC-free by design: a forged cursor can only produce a
differently-ordered page of data the caller is already allowed to see.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

from app.config import settings
from app.core.exceptions import BadRequest

T = TypeVar("T")


def encode_cursor(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), default=_json_default).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> dict[str, Any]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except Exception as exc:
        raise BadRequest("Malformed pagination cursor", code="bad_cursor") from exc
    if not isinstance(payload, dict):
        raise BadRequest("Malformed pagination cursor", code="bad_cursor")
    return payload


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return str(value)


def parse_cursor_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True)
class PageRequest:
    """Normalised pagination inputs, produced by the ``paginate`` dependency."""

    limit: int
    cursor: dict[str, Any] | None

    @property
    def fetch_limit(self) -> int:
        """Fetch one extra row to learn whether another page exists, without a COUNT."""
        return self.limit + 1

    def cursor_value(self, key: str) -> Any:
        return self.cursor.get(key) if self.cursor else None


def make_page_request(limit: int | None, cursor: str | None) -> PageRequest:
    # ``limit=0`` is a client mistake, not "use the default" — say so rather than silently
    # substituting a page size the caller did not ask for.
    if limit is not None and limit < 1:
        raise BadRequest("limit must be at least 1", code="bad_limit")
    effective = min(limit or settings.DEFAULT_PAGE_SIZE, settings.MAX_PAGE_SIZE)
    return PageRequest(limit=effective, cursor=decode_cursor(cursor) if cursor else None)


class Page(BaseModel, Generic[T]):
    """The list envelope every collection endpoint returns."""

    items: list[T]
    next_cursor: str | None = Field(default=None, description="Opaque cursor for the next page")
    has_more: bool = False
    total: int | None = Field(
        default=None,
        description="Only populated where an exact count is cheap; never for feeds",
    )

    @classmethod
    def build(
        cls,
        rows: list[Any],
        page: PageRequest,
        cursor_fn: Any,
        *,
        total: int | None = None,
    ) -> Page[T]:
        """Trim the sentinel row and derive the next cursor from the final item."""
        has_more = len(rows) > page.limit
        visible = rows[: page.limit]
        next_cursor = encode_cursor(cursor_fn(visible[-1])) if (has_more and visible) else None
        return cls(items=visible, next_cursor=next_cursor, has_more=has_more, total=total)


def empty_page() -> Page[Any]:
    return Page(items=[], next_cursor=None, has_more=False)
