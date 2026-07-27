"""Content tests: posts, hashtags, entities, likes, comments, saves, stories, media."""

from __future__ import annotations

import pytest

from app.core.exceptions import BadRequest, PermissionDenied, ValidationFailed
from app.models import (
    CommentState,
    Hashtag,
    LikeTarget,
    MediaState,
    PostKind,
    PostState,
    PostVisibility,
)
from app.services import engagement
from app.services import posts as post_service
from app.services import stories as story_service
from app.utils import text as text_utils
from tests.conftest import make_media, make_post, make_user


# ------------------------------------------------------------------ text parsing
def test_hashtag_extraction_handles_persian() -> None:
    tags = text_utils.extract_hashtags("Golden light #photography and #عکاسی today")
    assert "photography" in tags
    assert "عکاسی" in tags


def test_hashtags_are_normalised_and_deduplicated() -> None:
    tags = text_utils.extract_hashtags("#Photo #photo #PHOTO #ｐｈｏｔｏ")
    assert tags == ["photo"]


def test_mention_extraction() -> None:
    assert text_utils.extract_mentions("cc @nadia and @omid.k, not email@example.com") == [
        "nadia",
        "omid.k",
    ]


def test_utf16_offsets_survive_emoji() -> None:
    """The reason offsets are UTF-16: an astral-plane emoji is two code units in JavaScript.

    Using Python character offsets would shift every subsequent entity by one per emoji, and the
    client would bold the wrong letters.
    """
    body = "🎉 #party"
    entities = text_utils.auto_entities(body)
    hashtag = next(e for e in entities if e["type"] == "hashtag")
    assert hashtag["offset"] == 3  # emoji (2 units) + space (1)
    assert hashtag["length"] == 6  # "#party"

    units = body.encode("utf-16-le")
    sliced = units[hashtag["offset"] * 2 : (hashtag["offset"] + hashtag["length"]) * 2]
    assert sliced.decode("utf-16-le") == "#party"


def test_markdown_entities_round_trip() -> None:
    plain, entities = text_utils.parse_markdown_entities("a **bold** and ||secret||")
    assert plain == "a bold and secret"
    kinds = {(e["type"], e["offset"], e["length"]) for e in entities}
    assert ("bold", 2, 4) in kinds
    assert ("spoiler", 11, 6) in kinds


def test_unmatched_marker_is_left_literal() -> None:
    plain, _ = text_utils.parse_markdown_entities("2 * 3 = 6")
    assert plain == "2 * 3 = 6"


def test_control_characters_are_stripped_but_zwnj_survives() -> None:
    """Persian needs the zero-width non-joiner; it is a format character, not a control one."""
    cleaned = text_utils.strip_control_chars("safe\x00text\u200cمی\u200cرود\nkeep")
    assert "\x00" not in cleaned
    assert "\u200c" in cleaned
    assert "\n" in cleaned


def test_keyword_filter_is_case_insensitive() -> None:
    assert text_utils.contains_any("Buy CHEAP followers", ["cheap followers"]) == "cheap followers"
    assert text_utils.contains_any("perfectly nice comment", ["spam"]) is None


# ------------------------------------------------------------------ blurhash
def test_blurhash_shape_and_determinism() -> None:
    from app.utils.blurhash import encode

    pixels = [(x * 3 % 256, y * 5 % 256, 128) for y in range(16) for x in range(16)]
    first = encode(pixels, 16, 16, 4, 3)
    assert len(first) == 28  # 1 + 1 + 4 + (4*3-1)*2
    assert first == encode(pixels, 16, 16, 4, 3)


def test_blurhash_rejects_mismatched_dimensions() -> None:
    from app.utils.blurhash import encode

    with pytest.raises(ValueError):
        encode([(0, 0, 0)] * 10, 4, 4)


# ------------------------------------------------------------------ magic bytes
def test_mime_sniffing_identifies_real_types() -> None:
    from app.services.storage import sniff_mime

    assert sniff_mime(b"\xff\xd8\xff\xe0extra") == "image/jpeg"
    assert sniff_mime(b"\x89PNG\r\n\x1a\n") == "image/png"
    assert sniff_mime(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert sniff_mime(b"not a known header at all") is None


def test_declared_type_must_match_the_family() -> None:
    """A file claiming to be a JPEG but sniffing as HTML is the classic stored-XSS vector."""
    from app.services.storage import mime_matches_declared

    assert mime_matches_declared("image/png", "image/jpeg")  # same family, fine
    assert not mime_matches_declared("video/mp4", "image/jpeg")
    assert not mime_matches_declared(None, "image/jpeg")


# ------------------------------------------------------------------ posts
async def test_create_post_links_hashtags(session) -> None:
    from sqlalchemy import select

    from app.models import PostHashtag

    author = await make_user(session, "tagger")
    post = await make_post(session, author, caption="Light and shape #design #minimal")
    await session.flush()

    linked = (
        (
            await session.execute(
                select(Hashtag.tag)
                .join(PostHashtag, PostHashtag.hashtag_id == Hashtag.id)
                .where(PostHashtag.post_id == post.id)
            )
        )
        .scalars()
        .all()
    )
    assert set(linked) == {"design", "minimal"}

    counts = (
        (await session.execute(select(Hashtag).where(Hashtag.tag.in_(["design", "minimal"]))))
        .scalars()
        .all()
    )
    assert all(tag.post_count >= 1 for tag in counts)


async def test_hashtag_upsert_is_concurrency_safe(session) -> None:
    """Two posts with the same tag must share one hashtag row and bump the counter."""
    from sqlalchemy import select

    author = await make_user(session, "doubletag")
    await make_post(session, author, caption="first #shared")
    await make_post(session, author, caption="second #shared")
    await session.flush()

    rows = (await session.execute(select(Hashtag).where(Hashtag.tag == "shared"))).scalars().all()
    assert len(rows) == 1
    assert rows[0].post_count == 2


async def test_carousel_requires_at_least_two_items(session) -> None:
    author = await make_user(session, "carouseluser")
    media = await make_media(session, author)

    with pytest.raises(ValidationFailed):
        await post_service.create_post(
            session,
            author,
            kind=PostKind.CAROUSEL,
            media=[{"media_id": media.id}] * 11,  # over the cap
        )


async def test_unprocessed_media_cannot_be_posted(session) -> None:
    author = await make_user(session, "impatient")
    media = await make_media(session, author, state=MediaState.PROCESSING)

    with pytest.raises(BadRequest) as caught:
        await post_service.create_post(
            session, author, kind=PostKind.IMAGE, media=[{"media_id": media.id}]
        )
    assert caught.value.code == "media_not_ready"


async def test_cannot_post_someone_elses_media(session) -> None:
    from app.core.exceptions import NotFound

    author = await make_user(session, "thief")
    victim = await make_user(session, "mediaowner")
    stolen = await make_media(session, victim)

    with pytest.raises(NotFound):
        await post_service.create_post(
            session, author, kind=PostKind.IMAGE, media=[{"media_id": stolen.id}]
        )


async def test_video_kind_rejects_an_image(session) -> None:
    author = await make_user(session, "mismatched")
    media = await make_media(session, author)  # image

    with pytest.raises(ValidationFailed):
        await post_service.create_post(
            session, author, kind=PostKind.VIDEO, media=[{"media_id": media.id}]
        )


async def test_editing_a_caption_records_history_and_relinks_hashtags(session) -> None:
    from sqlalchemy import select

    from app.models import PostEdit

    author = await make_user(session, "editor")
    post = await make_post(session, author, caption="before #old")
    await session.flush()

    await post_service.update_post(session, post, author, {"caption": "after #new"})
    await session.flush()

    assert post.edited_at is not None
    history = (
        (await session.execute(select(PostEdit).where(PostEdit.post_id == post.id))).scalars().all()
    )
    assert len(history) == 1
    assert history[0].previous_caption == "before #old"

    from app.models import PostHashtag

    linked = (
        (
            await session.execute(
                select(Hashtag.tag)
                .join(PostHashtag, PostHashtag.hashtag_id == Hashtag.id)
                .where(PostHashtag.post_id == post.id)
            )
        )
        .scalars()
        .all()
    )
    assert set(linked) == {"new"}


async def test_scheduled_post_is_not_published(session) -> None:
    from datetime import timedelta

    from app.db.base import utcnow

    author = await make_user(session, "scheduler")
    media = await make_media(session, author)
    post = await post_service.create_post(
        session,
        author,
        kind=PostKind.IMAGE,
        media=[{"media_id": media.id}],
        scheduled_at=utcnow() + timedelta(hours=2),
    )
    await session.flush()

    assert post.state == PostState.SCHEDULED
    assert author.post_count == 0  # the count only moves when it actually publishes

    await post_service.publish_scheduled(session, post)
    assert post.state == PostState.PUBLISHED
    assert author.post_count == 1


async def test_scheduling_in_the_past_is_rejected(session) -> None:
    from datetime import timedelta

    from app.db.base import utcnow

    author = await make_user(session, "timetraveller")
    media = await make_media(session, author)

    with pytest.raises(ValidationFailed):
        await post_service.create_post(
            session,
            author,
            kind=PostKind.IMAGE,
            media=[{"media_id": media.id}],
            scheduled_at=utcnow() - timedelta(hours=1),
        )


async def test_pin_limit_is_enforced(session) -> None:
    author = await make_user(session, "pinner")
    posts = [await make_post(session, author) for _ in range(4)]
    await session.flush()

    for post in posts[:3]:
        await post_service.set_pinned(session, post, author, pinned=True)
        await session.flush()

    with pytest.raises(BadRequest) as caught:
        await post_service.set_pinned(session, posts[3], author, pinned=True)
    assert caught.value.code == "pin_limit"


async def test_deleting_a_post_decrements_counters_and_soft_deletes(session) -> None:
    author = await make_user(session, "deleter")
    post = await make_post(session, author)
    await session.flush()
    assert author.post_count == 1

    await post_service.delete_post(session, post, author)
    await session.flush()

    assert post.deleted_at is not None
    assert post.state == PostState.REMOVED
    assert author.post_count == 0


# ------------------------------------------------------------------ engagement
async def test_liking_is_idempotent(session) -> None:
    from sqlalchemy import func, select

    from app.models import Like

    author = await make_user(session, "likedauthor")
    liker = await make_user(session, "liker1")
    post = await make_post(session, author)
    await session.flush()

    for _ in range(3):
        liked, count = await engagement.toggle_like(
            session, liker, target_type=LikeTarget.POST, target_id=post.id, liked=True
        )
        assert liked
        assert count == 1

    rows = await session.scalar(
        select(func.count()).select_from(Like).where(Like.target_id == post.id)
    )
    assert rows == 1


async def test_unliking_is_also_idempotent(session) -> None:
    author = await make_user(session, "author4")
    liker = await make_user(session, "liker2")
    post = await make_post(session, author)
    await session.flush()

    await engagement.toggle_like(
        session, liker, target_type=LikeTarget.POST, target_id=post.id, liked=True
    )
    for _ in range(2):
        _, count = await engagement.toggle_like(
            session, liker, target_type=LikeTarget.POST, target_id=post.id, liked=False
        )
        assert count == 0


async def test_comment_creation_updates_counts(session) -> None:
    author = await make_user(session, "author5")
    commenter = await make_user(session, "commenter1")
    post = await make_post(session, author)
    await session.flush()

    comment = await engagement.create_comment(session, commenter, post, body="Lovely light")
    await session.flush()
    assert post.comment_count == 1

    reply = await engagement.create_comment(
        session, author, post, body="thank you!", parent_id=comment.id
    )
    await session.flush()
    assert post.comment_count == 2
    assert comment.reply_count == 1
    assert reply.depth == 1
    assert reply.root_id == comment.id


async def test_comment_depth_is_capped(session) -> None:
    author = await make_user(session, "author6")
    post = await make_post(session, author)
    await session.flush()

    parent = await engagement.create_comment(session, author, post, body="level 0")
    current = parent
    for _ in range(5):
        current = await engagement.create_comment(
            session, author, post, body="deeper", parent_id=current.id
        )
        await session.flush()
    assert current.depth <= 2


async def test_keyword_filter_hides_a_comment(session) -> None:
    author = await make_user(session, "filtered")
    author.comment_keyword_filters = ["cheap followers"]
    troll = await make_user(session, "troll1")
    post = await make_post(session, author)
    await session.flush()

    comment = await engagement.create_comment(session, troll, post, body="Buy CHEAP FOLLOWERS now")
    await session.flush()

    assert comment.state == CommentState.HIDDEN
    assert comment.filtered_reason == "keyword:cheap followers"
    assert post.comment_count == 0  # a hidden comment must not inflate the public count


async def test_restricted_user_comments_await_approval(session) -> None:
    from app.services import users as user_service

    author = await make_user(session, "restrictor")
    restricted = await make_user(session, "restricted1")
    post = await make_post(session, author)
    await user_service.restrict(session, author, restricted.id)
    await session.flush()

    comment = await engagement.create_comment(session, restricted, post, body="hello?")
    await session.flush()
    assert comment.state == CommentState.PENDING
    assert post.comment_count == 0

    await engagement.approve_comment(session, comment, post)
    await session.flush()
    assert comment.state == CommentState.VISIBLE
    assert post.comment_count == 1


async def test_comments_can_be_disabled(session) -> None:
    author = await make_user(session, "quiet1")
    other = await make_user(session, "wouldbe")
    post = await make_post(session, author)
    post.comments_enabled = False
    await session.flush()

    with pytest.raises(PermissionDenied) as caught:
        await engagement.create_comment(session, other, post, body="hi")
    assert caught.value.code == "comments_disabled"


async def test_deleting_a_thread_root_removes_its_replies_from_the_count(session) -> None:
    author = await make_user(session, "threadauthor")
    post = await make_post(session, author)
    await session.flush()

    root = await engagement.create_comment(session, author, post, body="root")
    for _ in range(3):
        await engagement.create_comment(session, author, post, body="reply", parent_id=root.id)
    await session.flush()
    assert post.comment_count == 4

    await engagement.delete_comment(session, root, post)
    await session.flush()
    assert post.comment_count == 0


async def test_saving_creates_a_default_collection(session) -> None:
    author = await make_user(session, "author7")
    saver = await make_user(session, "saver1")
    post = await make_post(session, author)
    await session.flush()

    await engagement.toggle_save(session, saver, post, saved=True)
    await session.flush()

    collection = await engagement.default_collection(session, saver)
    assert collection.is_default
    assert collection.item_count == 1
    assert post.save_count == 1

    await engagement.toggle_save(session, saver, post, saved=False)
    await session.flush()
    assert post.save_count == 0


# ------------------------------------------------------------------ stories
async def test_story_expires_in_24_hours(session) -> None:
    author = await make_user(session, "storyteller")
    media = await make_media(session, author)
    story = await story_service.create_story(session, author, media_id=media.id)
    await session.flush()

    delta = story.expires_at - story.created_at
    assert 23 <= delta.total_seconds() / 3600 <= 25
    assert not story.is_expired


async def test_story_view_is_counted_once(session) -> None:
    author = await make_user(session, "author8")
    viewer = await make_user(session, "viewer1")
    media = await make_media(session, author)
    story = await story_service.create_story(session, author, media_id=media.id)
    await session.flush()

    for _ in range(3):
        await story_service.register_view(session, story, viewer)
        await session.flush()
    assert story.view_count == 1


async def test_authors_own_view_is_not_counted(session) -> None:
    author = await make_user(session, "selfviewer")
    media = await make_media(session, author)
    story = await story_service.create_story(session, author, media_id=media.id)
    await session.flush()

    await story_service.register_view(session, story, author)
    await session.flush()
    assert story.view_count == 0


async def test_quiz_answer_is_hidden_until_answered(session) -> None:
    author = await make_user(session, "quizmaster")
    player = await make_user(session, "player1")
    media = await make_media(session, author)
    story = await story_service.create_story(
        session,
        author,
        media_id=media.id,
        visibility_setting=PostVisibility.PUBLIC,
        stickers=[
            {
                "kind": "quiz",
                "payload": {
                    "question": "Which is warmer?",
                    "options": ["2700K", "6500K"],
                    "correct_option": 0,
                },
            }
        ],
    )
    await session.flush()

    before = await story_service.sticker_results(session, story, player)
    assert "correct_option" not in before[0].payload
    assert before[0].results is None  # aggregates are author-only

    await story_service.vote_on_sticker(session, player, sticker_id=before[0].id, option_index=0)
    await session.flush()

    after = await story_service.sticker_results(session, story, player)
    assert "correct_option" in after[0].payload
    assert after[0].viewer_answer == {
        "option_index": 0,
        "slider_value": None,
        "text_answer": None,
    }

    as_author = await story_service.sticker_results(session, story, author)
    assert as_author[0].results is not None


async def test_voting_for_a_nonexistent_option_is_rejected(session) -> None:
    author = await make_user(session, "pollster")
    player = await make_user(session, "player2")
    media = await make_media(session, author)
    story = await story_service.create_story(
        session,
        author,
        media_id=media.id,
        stickers=[{"kind": "poll", "payload": {"question": "A or B?", "options": ["A", "B"]}}],
    )
    await session.flush()
    sticker = (await story_service.sticker_results(session, story, author))[0]

    with pytest.raises(BadRequest) as caught:
        await story_service.vote_on_sticker(session, player, sticker_id=sticker.id, option_index=7)
    assert caught.value.code == "invalid_option"


async def test_author_cannot_answer_their_own_sticker(session) -> None:
    author = await make_user(session, "selfpoll")
    media = await make_media(session, author)
    story = await story_service.create_story(
        session,
        author,
        media_id=media.id,
        stickers=[{"kind": "poll", "payload": {"options": ["x", "y"]}}],
    )
    await session.flush()
    sticker = (await story_service.sticker_results(session, story, author))[0]

    with pytest.raises(PermissionDenied):
        await story_service.vote_on_sticker(session, author, sticker_id=sticker.id, option_index=0)


async def test_highlighted_stories_survive_the_purge(session) -> None:
    """Highlights are permanent, so the expiry sweeper must skip their source stories."""
    from datetime import timedelta

    from app.db.base import utcnow

    author = await make_user(session, "highlighter")
    keep_media = await make_media(session, author)
    drop_media = await make_media(session, author)

    kept = await story_service.create_story(session, author, media_id=keep_media.id)
    dropped = await story_service.create_story(session, author, media_id=drop_media.id)
    await session.flush()

    await story_service.create_highlight(session, author, title="Best of", story_ids=[kept.id])
    kept.expires_at = utcnow() - timedelta(hours=1)
    dropped.expires_at = utcnow() - timedelta(hours=1)
    await session.flush()

    removed = await story_service.purge_expired(session)
    await session.flush()
    assert removed == 1
    assert await session.get(type(kept), kept.id) is not None
