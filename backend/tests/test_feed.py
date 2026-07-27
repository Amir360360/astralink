"""Feed, fan-out, pagination and ranking tests."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.core.pagination import (
    decode_cursor,
    encode_cursor,
    make_page_request,
    parse_cursor_datetime,
)
from app.db.base import utcnow
from app.models import FeedEntry, Post, PostVisibility
from app.services import fanout, feed_ranker
from app.services import users as user_service
from tests.conftest import make_post, make_user


# ------------------------------------------------------------------ pagination
def test_cursor_roundtrip() -> None:
    payload = {"s": 1.2345, "i": "019f-abc"}
    assert decode_cursor(encode_cursor(payload)) == payload


def test_cursor_is_opaque_and_url_safe() -> None:
    cursor = encode_cursor({"c": utcnow(), "i": "x"})
    assert "=" not in cursor  # padding stripped so it survives a bare query string
    assert "/" not in cursor and "+" not in cursor


def test_malformed_cursor_is_a_client_error() -> None:
    from app.core.exceptions import BadRequest

    for bad in ("!!!!", "eyJ", "bm90LWpzb24"):
        with pytest.raises(BadRequest) as caught:
            decode_cursor(bad)
        assert caught.value.code == "bad_cursor"


def test_datetime_cursor_survives_the_round_trip() -> None:
    moment = utcnow()
    restored = parse_cursor_datetime(decode_cursor(encode_cursor({"c": moment}))["c"])
    assert abs((restored - moment).total_seconds()) < 0.001
    assert restored.tzinfo is not None


def test_page_size_is_clamped() -> None:
    assert make_page_request(None, None).limit == settings.DEFAULT_PAGE_SIZE
    assert make_page_request(9999, None).limit == settings.MAX_PAGE_SIZE
    assert make_page_request(7, None).limit == 7


def test_fetch_limit_adds_a_sentinel_row() -> None:
    """One extra row tells us whether another page exists without a COUNT query."""
    page = make_page_request(20, None)
    assert page.fetch_limit == 21


def test_invalid_limit_is_rejected() -> None:
    from app.core.exceptions import BadRequest

    for bad in (0, -1, -100):
        with pytest.raises(BadRequest) as caught:
            make_page_request(bad, None)
        assert caught.value.code == "bad_limit"


# ------------------------------------------------------------------ ranking maths
def test_recency_decays_on_the_configured_half_life() -> None:
    now = utcnow()
    fresh = feed_ranker.recency_term(now, now)
    half_life_old = feed_ranker.recency_term(
        now - timedelta(hours=settings.FEED_HALF_LIFE_HOURS), now
    )
    ancient = feed_ranker.recency_term(now - timedelta(days=30), now)

    assert fresh == pytest.approx(1.0)
    assert half_life_old == pytest.approx(0.3679, abs=0.001)  # exp(-1)
    assert ancient < 0.0001
    assert fresh > half_life_old > ancient


def test_recency_never_exceeds_one_for_future_timestamps() -> None:
    """A clock-skewed client must not be able to boost its own post above everything else."""
    now = utcnow()
    assert feed_ranker.recency_term(now + timedelta(hours=5), now) == pytest.approx(1.0)


def test_score_terms_are_individually_reported() -> None:
    now = utcnow()
    post = Post(
        author_id=None,  # type: ignore[arg-type]
        kind="image",  # type: ignore[arg-type]
        created_at=now,
        engagement_score=2.0,
        like_count=10,
    )
    scored = feed_ranker.score_post(
        post, now=now, affinity_score=0.5, seen_count=0, reason="following"
    )

    expected = (
        settings.FEED_W_RECENCY * 1.0
        + settings.FEED_W_AFFINITY * 0.5
        + settings.FEED_W_ENGAGEMENT * 2.0
    )
    assert scored.score == pytest.approx(expected, abs=1e-6)
    assert scored.explanation.recency == pytest.approx(settings.FEED_W_RECENCY)
    assert scored.explanation.affinity == pytest.approx(settings.FEED_W_AFFINITY * 0.5)
    assert scored.explanation.reason == "following"


def test_seen_penalty_reduces_the_score_and_saturates() -> None:
    now = utcnow()
    post = Post(
        author_id=None,  # type: ignore[arg-type]
        kind="image",  # type: ignore[arg-type]
        created_at=now,
        engagement_score=1.0,
    )
    unseen = feed_ranker.score_post(post, now=now, affinity_score=0, seen_count=0, reason="x")
    seen_once = feed_ranker.score_post(post, now=now, affinity_score=0, seen_count=1, reason="x")
    seen_many = feed_ranker.score_post(post, now=now, affinity_score=0, seen_count=50, reason="x")

    assert unseen.score > seen_once.score > seen_many.score
    # The penalty is capped, so a heavily-seen post is deprioritised but not banished forever.
    assert seen_many.explanation.seen_penalty == pytest.approx(settings.FEED_W_SEEN_PENALTY)


def test_affinity_moves_the_ranking(session) -> None:
    now = utcnow()
    old = Post(
        author_id=None,  # type: ignore[arg-type]
        kind="image",  # type: ignore[arg-type]
        created_at=now - timedelta(hours=30),
        engagement_score=0.5,
    )
    fresh = Post(
        author_id=None,  # type: ignore[arg-type]
        kind="image",  # type: ignore[arg-type]
        created_at=now,
        engagement_score=0.5,
    )

    # A close friend's older post can outrank a stranger's newer one — that is the point.
    close_old = feed_ranker.score_post(old, now=now, affinity_score=1.0, seen_count=0, reason="x")
    stranger_fresh = feed_ranker.score_post(
        fresh, now=now, affinity_score=0.0, seen_count=0, reason="x"
    )
    assert close_old.score < stranger_fresh.score  # recency still wins at this gap

    much_older = Post(
        author_id=None,  # type: ignore[arg-type]
        kind="image",  # type: ignore[arg-type]
        created_at=now - timedelta(hours=3),
        engagement_score=0.5,
    )
    close_recent = feed_ranker.score_post(
        much_older, now=now, affinity_score=1.0, seen_count=0, reason="x"
    )
    assert close_recent.score > stranger_fresh.score


# ------------------------------------------------------------------ fan-out
async def test_fanout_pushes_to_every_follower(session) -> None:
    author = await make_user(session, "broadcaster")
    followers = [await make_user(session, f"listener{i}") for i in range(5)]
    for follower in followers:
        await user_service.follow(session, follower, author)
    await session.flush()

    post = await make_post(session, author)
    await session.flush()

    result = await fanout.fanout_post(session, post.id)
    await session.flush()
    assert result["pushed"] == 5
    assert result["mode"] == 0

    entries = await session.scalar(
        select(func.count()).select_from(FeedEntry).where(FeedEntry.post_id == post.id)
    )
    assert entries == 5


async def test_fanout_is_idempotent(session) -> None:
    """Celery retries, so a second fan-out must not duplicate timeline rows."""
    author = await make_user(session, "retryauthor")
    follower = await make_user(session, "retryfollower")
    await user_service.follow(session, follower, author)
    await session.flush()

    post = await make_post(session, author)
    await session.flush()
    await fanout.fanout_post(session, post.id)
    await fanout.fanout_post(session, post.id)
    await session.flush()

    entries = await session.scalar(
        select(func.count()).select_from(FeedEntry).where(FeedEntry.post_id == post.id)
    )
    assert entries == 1


async def test_celebrity_posts_are_not_fanned_out(session) -> None:
    """Above the threshold we switch to pull-on-read; writing millions of rows is the thing we
    are avoiding."""
    author = await make_user(session, "megastar")
    author.follower_count = settings.FANOUT_CELEBRITY_THRESHOLD + 1
    follower = await make_user(session, "onefan")
    await user_service.follow(session, follower, author)
    await session.flush()

    post = await make_post(session, author)
    await session.flush()

    result = await fanout.fanout_post(session, post.id)
    await session.flush()
    assert result["pushed"] == 0
    assert result["mode"] == 1

    entries = await session.scalar(
        select(func.count()).select_from(FeedEntry).where(FeedEntry.post_id == post.id)
    )
    assert entries == 0


async def test_celebrity_posts_still_reach_the_feed_via_pull(session) -> None:
    author = await make_user(session, "pullstar")
    author.follower_count = settings.FANOUT_CELEBRITY_THRESHOLD + 1
    viewer = await make_user(session, "pullviewer")
    await user_service.follow(session, viewer, author)
    await session.flush()

    post = await make_post(session, author)
    await session.flush()
    await fanout.fanout_post(session, post.id)
    await session.flush()

    page = await feed_ranker.build_feed(session, viewer, make_page_request(20, None))
    assert post.id in {item.post.id for item in page.items}
    assert next(i for i in page.items if i.post.id == post.id).explanation.reason == "celebrity"


async def test_fanout_skips_blocked_followers(session) -> None:
    author = await make_user(session, "blockedauthor")
    ok_follower = await make_user(session, "okfollower")
    hostile = await make_user(session, "hostilefollower")
    for follower in (ok_follower, hostile):
        await user_service.follow(session, follower, author)
    await session.flush()

    await user_service.block(session, hostile, author)
    await session.flush()

    post = await make_post(session, author)
    await session.flush()
    result = await fanout.fanout_post(session, post.id)
    await session.flush()

    assert result["pushed"] == 1
    recipients = (
        (await session.execute(select(FeedEntry.user_id).where(FeedEntry.post_id == post.id)))
        .scalars()
        .all()
    )
    assert list(recipients) == [ok_follower.id]


async def test_fanout_skips_muted_followers(session) -> None:
    from app.models import MuteScope

    author = await make_user(session, "mutedauthor")
    listener = await make_user(session, "attentive")
    muter = await make_user(session, "muterfollower")
    for follower in (listener, muter):
        await user_service.follow(session, follower, author)
    await user_service.mute(session, muter, author.id, MuteScope.POSTS)
    await session.flush()

    post = await make_post(session, author)
    await session.flush()
    result = await fanout.fanout_post(session, post.id)
    await session.flush()
    assert result["pushed"] == 1


async def test_close_friends_post_only_reaches_close_friends(session) -> None:
    author = await make_user(session, "cfauthor")
    friend = await make_user(session, "cffriend")
    other = await make_user(session, "cfother")
    for follower in (friend, other):
        await user_service.follow(session, follower, author)
    await user_service.set_close_friends(session, author, [friend.id])
    await session.flush()

    post = await make_post(session, author, visibility="close_friends")
    await session.flush()
    result = await fanout.fanout_post(session, post.id)
    await session.flush()

    assert result["pushed"] == 1
    recipients = (
        (await session.execute(select(FeedEntry.user_id).where(FeedEntry.post_id == post.id)))
        .scalars()
        .all()
    )
    assert list(recipients) == [friend.id]


async def test_private_post_reaches_nobody(session) -> None:
    author = await make_user(session, "privateauthor")
    follower = await make_user(session, "wouldbereader")
    await user_service.follow(session, follower, author)
    await session.flush()

    post = await make_post(session, author, visibility="private")
    await session.flush()
    result = await fanout.fanout_post(session, post.id)
    assert result["pushed"] == 0


async def test_unfollowing_purges_the_timeline(session) -> None:
    """Otherwise an unfollowed account keeps appearing until its entries age out."""
    author = await make_user(session, "unfollowedauthor")
    follower = await make_user(session, "quitter")
    await user_service.follow(session, follower, author)
    await session.flush()

    post = await make_post(session, author)
    await session.flush()
    await fanout.fanout_post(session, post.id)
    await session.flush()

    await user_service.unfollow(session, follower, author)
    await session.flush()

    entries = await session.scalar(
        select(func.count()).select_from(FeedEntry).where(FeedEntry.user_id == follower.id)
    )
    assert entries == 0


async def test_follow_backfills_recent_posts(session) -> None:
    """A brand-new follow must show something immediately, or following feels broken."""
    author = await make_user(session, "backfillauthor")
    for _ in range(3):
        await make_post(session, author)
    await session.flush()

    newcomer = await make_user(session, "newfollower")
    await user_service.follow(session, newcomer, author)
    await session.flush()

    backfilled = await fanout.backfill_timeline(session, newcomer, author.id)
    await session.flush()
    assert backfilled == 3

    page = await feed_ranker.build_feed(session, newcomer, make_page_request(20, None))
    assert len(page.items) == 3


# ------------------------------------------------------------------ feed assembly
async def test_feed_enforces_author_diversity(session) -> None:
    """One prolific friend must not be able to own the whole page."""
    author = await make_user(session, "prolific")
    viewer = await make_user(session, "diverseviewer")
    await user_service.follow(session, viewer, author)
    await session.flush()

    for _ in range(10):
        post = await make_post(session, author)
        await session.flush()
        await fanout.fanout_post(session, post.id)
    await session.flush()

    page = await feed_ranker.build_feed(session, viewer, make_page_request(20, None))
    from_author = sum(1 for item in page.items if item.post.author_id == author.id)
    assert from_author <= settings.FEED_MAX_PER_AUTHOR


async def test_feed_pages_do_not_overlap(session) -> None:
    viewer = await make_user(session, "scroller")
    authors = [await make_user(session, f"author_{i}") for i in range(6)]
    for author in authors:
        await user_service.follow(session, viewer, author)
    await session.flush()

    for author in authors:
        for _ in range(3):
            post = await make_post(session, author)
            await session.flush()
            await fanout.fanout_post(session, post.id)
    await session.flush()

    first = await feed_ranker.build_feed(session, viewer, make_page_request(5, None))
    assert first.has_more
    assert first.next_cursor is not None

    second = await feed_ranker.build_feed(session, viewer, make_page_request(5, first.next_cursor))
    first_ids = {item.post.id for item in first.items}
    second_ids = {item.post.id for item in second.items}
    assert not (first_ids & second_ids)


async def test_feed_scores_descend(session) -> None:
    viewer = await make_user(session, "orderviewer")
    authors = [await make_user(session, f"orderauthor{i}") for i in range(4)]
    for author in authors:
        await user_service.follow(session, viewer, author)
        post = await make_post(session, author)
        await session.flush()
        await fanout.fanout_post(session, post.id)
    await session.flush()

    page = await feed_ranker.build_feed(session, viewer, make_page_request(20, None))
    scores = [item.score for item in page.items]
    assert scores == sorted(scores, reverse=True)


async def test_own_posts_are_not_in_your_own_feed(session) -> None:
    """You already know what you posted; showing it back wastes a slot."""
    author = await make_user(session, "selffeeder")
    post = await make_post(session, author)
    await session.flush()
    await fanout.fanout_post(session, post.id)
    await session.flush()

    page = await feed_ranker.build_feed(session, author, make_page_request(20, None))
    assert post.id not in {item.post.id for item in page.items}


async def test_following_feed_is_strictly_chronological(session) -> None:
    viewer = await make_user(session, "chronoviewer")
    author = await make_user(session, "chronoauthor")
    await user_service.follow(session, viewer, author)
    await session.flush()

    posts = []
    for index in range(5):
        post = await make_post(session, author)
        post.created_at = utcnow() - timedelta(hours=index)
        posts.append(post)
    await session.flush()

    rows, _, _ = await feed_ranker.build_following_feed(
        session, viewer, make_page_request(20, None)
    )
    timestamps = [row.created_at for row in rows]
    assert timestamps == sorted(timestamps, reverse=True)


async def test_deleted_posts_leave_the_feed(session) -> None:
    from app.services.posts import delete_post

    author = await make_user(session, "deletingauthor")
    viewer = await make_user(session, "deletedviewer")
    await user_service.follow(session, viewer, author)
    await session.flush()

    post = await make_post(session, author)
    await session.flush()
    await fanout.fanout_post(session, post.id)
    await session.flush()

    assert (
        len((await feed_ranker.build_feed(session, viewer, make_page_request(20, None))).items) == 1
    )

    await delete_post(session, post, author)
    await session.flush()
    assert (await feed_ranker.build_feed(session, viewer, make_page_request(20, None))).items == []


async def test_reels_feed_only_contains_reels(session) -> None:
    from app.models import PostKind

    author = await make_user(session, "reelmaker")
    viewer = await make_user(session, "reelwatcher")
    await make_post(session, author, kind="image")
    await session.flush()

    from app.models import MediaKind
    from app.services.posts import create_post
    from tests.conftest import make_media

    video = await make_media(session, author, kind=MediaKind.VIDEO)
    await create_post(
        session, author, kind=PostKind.REEL, media=[{"media_id": video.id}], caption="a reel"
    )
    await session.flush()

    rows, _, _ = await feed_ranker.build_reels_feed(session, viewer, make_page_request(20, None))
    assert len(rows) == 1
    assert rows[0].kind == PostKind.REEL


async def test_explore_excludes_accounts_you_follow(session) -> None:
    from app.services import explore

    viewer = await make_user(session, "explorer")
    followed = await make_user(session, "alreadyfollowed")
    unknown = await make_user(session, "undiscovered")
    await user_service.follow(session, viewer, followed)
    await session.flush()

    followed_post = await make_post(session, followed)
    unknown_post = await make_post(session, unknown)
    await session.flush()

    rows, _, _ = await explore.explore_grid(session, viewer, make_page_request(20, None))
    ids = {row.id for row in rows}
    assert unknown_post.id in ids
    assert followed_post.id not in ids


async def test_visibility_still_applies_in_the_feed(session) -> None:
    """Belt and braces: even if a fan-out bug pushed a private post, the read path filters it."""
    author = await make_user(session, "leakyauthor")
    viewer = await make_user(session, "leakviewer")
    await user_service.follow(session, viewer, author)
    await session.flush()

    post = await make_post(session, author, visibility="public")
    await session.flush()
    await fanout.fanout_post(session, post.id)
    await session.flush()

    post.visibility = PostVisibility.PRIVATE
    await session.flush()

    from app.services import visibility

    assert not await visibility.can_view_post(session, viewer, post)

    # The materialised row survives, but the read path re-applies visibility, so the post must
    # not appear — and everything that *does* appear must pass the single-object check too.
    page = await feed_ranker.build_feed(session, viewer, make_page_request(20, None))
    assert post.id not in {item.post.id for item in page.items}
    for item in page.items:
        assert await visibility.can_view_post(session, viewer, item.post)
