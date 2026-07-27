"""Deterministic seed data.

The point of a seeder is that the app looks *alive* on first run: an empty feed teaches you
nothing about whether the feed works. This one creates 20 users, 60 posts, stories, comments,
likes, saves, 8 chats with real conversations, 3 channels, follows and notifications — with
timestamps spread across the past three weeks so ranking, trending and the story tray all have
something to chew on.

Two deliberate choices:

* **A fixed random seed.** Every run produces the same graph, so a screenshot or a test can rely
  on it.
* **Real generated images.** Gradients rendered with Pillow, with genuinely computed blurhashes.
  If object storage is reachable the bytes are uploaded; if not, the media rows are still marked
  ready with their blurhash, so the UI renders proper gradient placeholders instead of grey
  boxes. That keeps `docker compose up` and a bare local run both looking correct.
"""

from __future__ import annotations

import asyncio
import io
import random
import sys
from datetime import timedelta

from sqlalchemy import select, text

from app.config import settings
from app.core.logging import configure_logging, get_logger
from app.core.security import hash_password
from app.db.base import utcnow
from app.db.session import dispose_engines, session_scope
from app.models import (
    AccountStatus,
    AccountType,
    Chat,
    ChatKind,
    ChatMember,
    ChatMemberRole,
    Collection,
    Comment,
    FeatureFlag,
    Follow,
    FollowState,
    Like,
    LikeTarget,
    Media,
    MediaKind,
    MediaState,
    Message,
    MessageKind,
    NotificationKind,
    Post,
    PostKind,
    PostMedia,
    PostState,
    PostVisibility,
    Product,
    ProductKind,
    Save,
    Story,
    StorySticker,
    StoryView,
    User,
)
from app.models.chat import DEFAULT_ADMIN_RIGHTS, DEFAULT_GROUP_PERMISSIONS
from app.services import storage
from app.utils import blurhash as blurhash_util
from app.utils.ids import uuid7, uuid7_at

configure_logging()
logger = get_logger("seed")

RANDOM_SEED = 20260727
DEFAULT_PASSWORD = "astra-demo-passphrase"

PEOPLE: list[tuple[str, str, str, str]] = [
    ("nadia", "Nadia Karimi", "Product designer. Type nerd. Tehran → Berlin.", "en"),
    ("omid", "Omid Rahimi", "Backend engineer. Coffee, Postgres, long walks.", "fa"),
    ("lena", "Lena Fischer", "Photographer. Chasing light in old cities.", "en"),
    ("sam", "Sam Okafor", "Building small tools. Occasionally shipping them.", "en"),
    ("parisa", "Parisa Ahmadi", "معمار. عاشق نور و بتن.", "fa"),
    ("kai", "Kai Nakamura", "Sound design + field recordings.", "en"),
    ("mira", "Mira Solberg", "Cyclist. Cartographer. Rain enthusiast.", "en"),
    ("reza", "Reza Tabatabai", "Film photography, mostly Portra 400.", "fa"),
    ("juno", "Juno Alvarez", "Ceramics, slowly.", "en"),
    ("ada", "Ada Lindqvist", "Compiler engineer. Terrible at bios.", "en"),
    ("hugo", "Hugo Marchand", "Bread, mostly. Sometimes code.", "en"),
    ("sara", "Sara Nouri", "Illustrator. Ink and regret.", "fa"),
    ("theo", "Theo Bakker", "Runs a very small record label.", "en"),
    ("iris", "Iris Chen", "Data viz. Colour theory evangelist.", "en"),
    ("noor", "Noor Haddad", "Architecture student. Sketchbook always open.", "en"),
    ("finn", "Finn O'Sullivan", "Climbing, mostly badly.", "en"),
    ("yuki", "Yuki Tanaka", "Typeface design. Kerning until 3am.", "en"),
    ("elias", "Elias Weber", "Woodwork and quiet mornings.", "en"),
    ("zahra", "Zahra Moradi", "خبرنگار. داستان‌های شهری.", "fa"),
    ("astra", "AstraSocial", "Official account. Product news and changelogs.", "en"),
]

CAPTIONS = [
    "Golden hour on the old bridge. Nothing edited but the crop. #photography #goldenhour",
    "Three weeks of iteration for a corner radius nobody will consciously notice. #design",
    "The kind of morning that makes early alarms forgivable. #morning #coffee",
    "Finally shipped the thing. It is small. It works. #buildinpublic",
    "نور صبح روی دیوار آجری. هیچ فیلتری لازم نبود. #عکاسی",
    "Field recording from the harbour at 5am. Mostly gulls, one distant ferry. #sound",
    "New route, old bike, 84km. Legs are furious. #cycling",
    "Portra 400 continues to make everything look like a memory. #film #35mm",
    "Six failed bowls, one that survived the kiln. Progress is not linear. #ceramics",
    "Spent the afternoon reading about register allocation. Genuinely thrilling. #compilers",
    "Sourdough, day 400-something. Still learning. #baking",
    "Sketchbook spread from this week. Ink everywhere including me. #illustration",
    "Pressing 300 copies. If it flops I'll have very nice coasters. #music",
    "Rebuilt this chart three times before the story appeared. #dataviz",
    "Section drawing, 1:50. The stair is still wrong. #architecture",
    "Fell off twice, sent it on the third. #climbing",
    "Kerning pass on the lowercase g. It has ruined my week and I love it. #typography",
    "Oak, hand plane, no hurry. #woodworking",
    "روایت یک خیابان در ده عکس. #تهران",
    "Changelog: faster feed, better Persian typography, quieter notifications. #changelog",
    "Rain on the studio window is the best white noise there is.",
    "Colour study: seven greys and one blue that ruins everything.",
    "Reading week. Three books, two abandoned, one excellent.",
    "The espresso machine and I have reached an understanding.",
    "Walked 14km with no destination. Recommended.",
]

MESSAGES = [
    "hey! are we still on for tomorrow?",
    "just pushed the branch — have a look when you get a chance",
    "that photo you posted is genuinely lovely",
    "I think the spacing on the card is 2px off, but I might be losing my mind",
    "سلام! فردا وقت داری؟",
    "found a bug in the feed ranker, opening an issue now",
    "coffee at the usual place?",
    "did you see the changelog? the Persian type fix landed",
    "sending you the raw files tonight",
    "ok that's actually hilarious",
    "running 10 min late, sorry!",
    "this is the third time the build has failed on the same test 😤",
    "I'll take a look after lunch",
    "perfect, thanks!",
    "can you review the PR when you have a moment?",
    "the light in here right now is unreal",
    "let's ship it and see what breaks",
    "agreed. simplest thing that works.",
]

CHANNEL_POSTS = [
    "**AstraSocial 1.0** is here. Ranked feed, reels, stories, channels, bots — the lot.",
    "Performance note: the feed endpoint now runs in four queries regardless of page size.",
    "Persian typography pass shipped: Vazirmatn, correct RTL mirroring, Persian numerals.",
    "Accessibility: every image now requires alt text before publishing. No exceptions.",
    "Reels adaptive streaming is live — 240p through 1080p, HLS.",
]

GRADIENTS: list[tuple[tuple[int, int, int], tuple[int, int, int]]] = [
    ((10, 132, 255), (94, 92, 230)),
    ((191, 90, 242), (255, 55, 95)),
    ((48, 209, 88), (64, 200, 224)),
    ((255, 159, 10), (255, 69, 58)),
    ((94, 92, 230), (191, 90, 242)),
    ((255, 214, 10), (255, 159, 10)),
    ((64, 200, 224), (10, 132, 255)),
    ((255, 55, 95), (191, 90, 242)),
    ((28, 28, 30), (72, 72, 74)),
    ((242, 242, 247), (174, 174, 178)),
]


def render_gradient(index: int, width: int, height: int) -> tuple[bytes, str, str]:
    """Render a diagonal gradient and return ``(webp_bytes, blurhash, average_color)``."""
    from PIL import Image

    start, end = GRADIENTS[index % len(GRADIENTS)]
    image = Image.new("RGB", (width, height))
    pixels = image.load()
    assert pixels is not None  # PIL only returns None for unsupported modes
    denominator = max(1, width + height - 2)
    for y in range(height):
        for x in range(width):
            t = (x + y) / denominator
            pixels[x, y] = (
                int(start[0] + (end[0] - start[0]) * t),
                int(start[1] + (end[1] - start[1]) * t),
                int(start[2] + (end[2] - start[2]) * t),
            )

    thumb = image.copy()
    thumb.thumbnail((32, 32))
    sample = list(thumb.getdata())
    hashed = blurhash_util.encode(sample, thumb.width, thumb.height, 4, 3)
    average = blurhash_util.average_color(sample)

    buffer = io.BytesIO()
    image.save(buffer, format="WEBP", quality=85)
    return buffer.getvalue(), hashed, average


async def _try_upload(key: str, payload: bytes) -> bool:
    try:
        await storage.put_bytes(key, payload, "image/webp")
        return True
    except Exception:
        return False


async def seed() -> dict[str, int]:
    random.seed(RANDOM_SEED)
    counts: dict[str, int] = {}
    now = utcnow()
    storage_available = True

    async with session_scope() as session:
        existing = await session.scalar(select(text("count(*)")).select_from(User.__table__))
        if int(existing or 0) > 0:
            logger.warning("seed.already_populated", users=int(existing or 0))
            return {"skipped": int(existing or 0)}

        # ---------------------------------------------------------- users
        users: list[User] = []
        password_hash = hash_password(DEFAULT_PASSWORD)
        for index, (username, display_name, bio, locale) in enumerate(PEOPLE):
            created = now - timedelta(days=180 - index * 6, hours=index)
            user = User(
                id=uuid7_at(created),
                username=username,
                username_lower=username,
                email=f"{username}@astrasocial.example",
                password_hash=password_hash,
                display_name=display_name,
                bio=bio,
                locale=locale,
                pronouns=random.choice([None, "she/her", "he/him", "they/them"]),
                accent_hue=random.choice([211, 250, 285, 320, 145, 35]),
                status=AccountStatus.ACTIVE,
                email_verified_at=created,
                account_type=(
                    AccountType.BUSINESS
                    if username == "astra"
                    else (AccountType.CREATOR if index % 5 == 0 else AccountType.PERSONAL)
                ),
                is_verified=username in ("astra", "nadia", "lena"),
                is_staff=username == "astra",
                is_private=username in ("juno", "elias"),
                created_at=created,
                updated_at=created,
                last_seen_at=now - timedelta(minutes=random.randint(1, 6000)),
            )
            session.add(user)
            users.append(user)
        await session.flush()
        counts["users"] = len(users)
        by_name = {u.username: u for u in users}

        # ---------------------------------------------------------- avatars
        for index, user in enumerate(users):
            payload, hashed, average = render_gradient(index, 320, 320)
            key = storage.object_key("images", str(uuid7()), ".webp")
            if storage_available:
                storage_available = await _try_upload(key, payload)
            media = Media(
                id=uuid7_at(user.created_at),
                owner_id=user.id,
                kind=MediaKind.IMAGE,
                state=MediaState.READY,
                object_key=key,
                bucket=settings.S3_BUCKET,
                mime_type="image/webp",
                declared_mime_type="image/webp",
                size_bytes=len(payload),
                width=320,
                height=320,
                blurhash=hashed,
                average_color=average,
                alt_text=f"Abstract gradient avatar for {user.display_name}",
                exif_stripped=True,
                processed_at=user.created_at,
                created_at=user.created_at,
                updated_at=user.created_at,
            )
            session.add(media)
            await session.flush()
            user.avatar_media_id = media.id
        counts["avatars"] = len(users)
        if not storage_available:
            logger.warning("seed.storage_unavailable_using_blurhash_only")

        # ---------------------------------------------------------- follow graph
        follow_count = 0
        for follower in users:
            # Everyone follows the official account; the rest is a plausible sparse graph.
            targets = {by_name["astra"].id}
            targets |= {
                candidate.id
                for candidate in random.sample(users, random.randint(5, 12))
                if candidate.id != follower.id
            }
            for target_id in targets:
                if target_id == follower.id:
                    continue
                target = next(u for u in users if u.id == target_id)
                state = (
                    FollowState.PENDING
                    if target.is_private and random.random() < 0.4
                    else FollowState.ACTIVE
                )
                created = now - timedelta(days=random.randint(1, 120))
                session.add(
                    Follow(
                        id=uuid7_at(created),
                        follower_id=follower.id,
                        followee_id=target_id,
                        state=state,
                        accepted_at=created if state == FollowState.ACTIVE else None,
                        created_at=created,
                        updated_at=created,
                    )
                )
                if state == FollowState.ACTIVE:
                    target.follower_count += 1
                    follower.following_count += 1
                follow_count += 1
        await session.flush()
        counts["follows"] = follow_count

        # ---------------------------------------------------------- posts
        posts: list[Post] = []
        for index in range(60):
            author = users[index % len(users)]
            created = now - timedelta(days=random.randint(0, 21), hours=random.randint(0, 23))
            kind = (
                PostKind.REEL
                if index % 7 == 0
                else (PostKind.CAROUSEL if index % 5 == 0 else PostKind.IMAGE)
            )
            caption = CAPTIONS[index % len(CAPTIONS)]

            post = Post(
                id=uuid7_at(created),
                author_id=author.id,
                kind=kind,
                state=PostState.PUBLISHED,
                visibility=PostVisibility.PUBLIC,
                caption=caption,
                comments_enabled=True,
                created_at=created,
                updated_at=created,
                published_at=created,
                like_count=random.randint(3, 480),
                comment_count=0,
                save_count=random.randint(0, 40),
                share_count=random.randint(0, 12),
                view_count=random.randint(50, 9000),
            )
            if index % 4 == 0:
                post.location_name = random.choice(
                    ["Tehran", "Berlin", "Lisbon", "Kyoto", "Oslo", "Tbilisi"]
                )
                post.location_lat = round(random.uniform(35.0, 60.0), 5)
                post.location_lng = round(random.uniform(-9.0, 52.0), 5)

            session.add(post)
            await session.flush()

            item_count = 3 if kind == PostKind.CAROUSEL else 1
            for position in range(item_count):
                payload, hashed, average = render_gradient(index + position, 1080, 1350)
                key = storage.object_key("images", str(uuid7()), ".webp")
                if storage_available:
                    await _try_upload(key, payload)
                media = Media(
                    id=uuid7_at(created),
                    owner_id=author.id,
                    kind=MediaKind.VIDEO if kind == PostKind.REEL else MediaKind.IMAGE,
                    state=MediaState.READY,
                    object_key=key,
                    bucket=settings.S3_BUCKET,
                    mime_type="image/webp",
                    declared_mime_type="image/webp",
                    size_bytes=len(payload),
                    width=1080,
                    height=1920 if kind == PostKind.REEL else 1350,
                    duration_seconds=random.uniform(8, 45) if kind == PostKind.REEL else None,
                    has_audio=kind == PostKind.REEL,
                    blurhash=hashed,
                    average_color=average,
                    alt_text=f"Gradient artwork accompanying: {caption[:60]}",
                    exif_stripped=True,
                    processed_at=created,
                    created_at=created,
                    updated_at=created,
                )
                session.add(media)
                await session.flush()
                session.add(
                    PostMedia(
                        id=uuid7_at(created),
                        post_id=post.id,
                        media_id=media.id,
                        position=position,
                        alt_text=media.alt_text,
                        created_at=created,
                        updated_at=created,
                    )
                )

            from app.services.posts import attach_hashtags, recompute_engagement_score

            await attach_hashtags(session, post)
            await recompute_engagement_score(session, post.id)
            author.post_count += 1
            posts.append(post)

        await session.flush()
        counts["posts"] = len(posts)

        # ---------------------------------------------------------- comments & likes
        comment_total = 0
        like_total = 0
        for post in posts:
            for _ in range(random.randint(0, 5)):
                commenter = random.choice(users)
                created = post.created_at + timedelta(minutes=random.randint(2, 3000))
                if created > now:
                    continue
                body = random.choice(
                    [
                        "This is beautiful.",
                        "The colour here is doing a lot of work.",
                        "عالیه!",
                        "How did you get the light like that?",
                        "Saved. Immediately.",
                        "Okay this is my new wallpaper.",
                        "The composition is so calm.",
                        "More of this please.",
                    ]
                )
                session.add(
                    Comment(
                        id=uuid7_at(created),
                        post_id=post.id,
                        author_id=commenter.id,
                        body=body,
                        like_count=random.randint(0, 18),
                        created_at=created,
                        updated_at=created,
                    )
                )
                post.comment_count += 1
                comment_total += 1

            # Real like rows for a subset, so "did I like this" is testable. The stored
            # like_count stays higher, standing in for the long tail.
            for liker in random.sample(users, min(len(users), random.randint(2, 8))):
                created = post.created_at + timedelta(minutes=random.randint(1, 4000))
                if created > now:
                    continue
                session.add(
                    Like(
                        id=uuid7_at(created),
                        user_id=liker.id,
                        target_type=LikeTarget.POST,
                        target_id=post.id,
                        created_at=created,
                    )
                )
                like_total += 1

        await session.flush()
        counts["comments"] = comment_total
        counts["likes"] = like_total

        # ---------------------------------------------------------- saves
        save_total = 0
        for user in users[:12]:
            collection = Collection(
                id=uuid7(),
                user_id=user.id,
                name="Saved",
                is_default=True,
                created_at=now,
                updated_at=now,
            )
            session.add(collection)
            await session.flush()
            for post in random.sample(posts, random.randint(2, 6)):
                created = now - timedelta(days=random.randint(0, 14))
                session.add(
                    Save(
                        id=uuid7_at(created),
                        user_id=user.id,
                        post_id=post.id,
                        collection_id=collection.id,
                        created_at=created,
                    )
                )
                collection.item_count += 1
                save_total += 1
        counts["saves"] = save_total

        # ---------------------------------------------------------- stories
        story_total = 0
        for user in users[:11]:
            for _ in range(random.randint(1, 3)):
                created = now - timedelta(hours=random.randint(1, 20))
                payload, hashed, average = render_gradient(story_total, 1080, 1920)
                key = storage.object_key("images", str(uuid7()), ".webp")
                if storage_available:
                    await _try_upload(key, payload)
                media = Media(
                    id=uuid7_at(created),
                    owner_id=user.id,
                    kind=MediaKind.IMAGE,
                    state=MediaState.READY,
                    object_key=key,
                    bucket=settings.S3_BUCKET,
                    mime_type="image/webp",
                    declared_mime_type="image/webp",
                    size_bytes=len(payload),
                    width=1080,
                    height=1920,
                    blurhash=hashed,
                    average_color=average,
                    alt_text="Story gradient",
                    exif_stripped=True,
                    processed_at=created,
                    created_at=created,
                    updated_at=created,
                )
                session.add(media)
                await session.flush()

                story = Story(
                    id=uuid7_at(created),
                    author_id=user.id,
                    media_id=media.id,
                    caption=random.choice(["", "morning", "on the way", "این‌جا", "studio"]),
                    visibility=PostVisibility.FOLLOWERS,
                    expires_at=created + timedelta(hours=settings.STORY_TTL_HOURS),
                    duration_seconds=5.0,
                    created_at=created,
                    updated_at=created,
                )
                session.add(story)
                await session.flush()

                # One poll sticker per few stories, so the interactive path has data.
                if story_total % 3 == 0:
                    session.add(
                        StorySticker(
                            id=uuid7_at(created),
                            story_id=story.id,
                            kind="poll",
                            geometry={"x": 0.5, "y": 0.7, "w": 0.7, "h": 0.18, "rotation": -2.0},
                            payload={
                                "question": "Film or digital?",
                                "options": ["Film", "Digital"],
                            },
                            created_at=created,
                            updated_at=created,
                        )
                    )

                for viewer in random.sample(users, random.randint(2, 9)):
                    if viewer.id == user.id:
                        continue
                    seen_at = created + timedelta(minutes=random.randint(1, 300))
                    if seen_at > now:
                        continue
                    session.add(
                        StoryView(
                            id=uuid7_at(seen_at),
                            story_id=story.id,
                            viewer_id=viewer.id,
                            reaction_emoji=random.choice([None, None, "🔥", "❤️", "👏"]),
                            created_at=seen_at,
                        )
                    )
                    story.view_count += 1
                story_total += 1

        await session.flush()
        counts["stories"] = story_total

        # ---------------------------------------------------------- chats
        chat_total = 0
        message_total = 0

        def new_member(chat_id, user_id, role=ChatMemberRole.MEMBER, joined=None) -> ChatMember:
            moment = joined or now
            return ChatMember(
                id=uuid7_at(moment),
                chat_id=chat_id,
                user_id=user_id,
                role=role,
                admin_rights=dict(DEFAULT_ADMIN_RIGHTS) if role == ChatMemberRole.OWNER else {},
                joined_at=moment,
                created_at=moment,
                updated_at=moment,
            )

        # Five direct chats.
        pairs = [
            ("nadia", "omid"),
            ("nadia", "lena"),
            ("omid", "sam"),
            ("parisa", "reza"),
            ("kai", "mira"),
        ]
        for left_name, right_name in pairs:
            left, right = by_name[left_name], by_name[right_name]
            created = now - timedelta(days=random.randint(2, 40))
            chat = Chat(
                id=uuid7_at(created),
                kind=ChatKind.DIRECT,
                dm_key=Chat.make_dm_key(left.id, right.id),
                creator_id=left.id,
                member_count=2,
                default_permissions=dict(DEFAULT_GROUP_PERMISSIONS),
                created_at=created,
                updated_at=created,
            )
            session.add(chat)
            await session.flush()
            members = [
                new_member(chat.id, left.id, joined=created),
                new_member(chat.id, right.id, joined=created),
            ]
            session.add_all(members)

            last: Message | None = None
            for seq in range(1, random.randint(6, 14)):
                sender = left if seq % 2 else right
                sent = created + timedelta(hours=seq * random.uniform(0.5, 8))
                if sent > now:
                    break
                message = Message(
                    id=uuid7_at(sent),
                    chat_id=chat.id,
                    seq=seq,
                    sender_id=sender.id,
                    kind=MessageKind.TEXT,
                    body=random.choice(MESSAGES),
                    created_at=sent,
                    updated_at=sent,
                )
                session.add(message)
                chat.message_count = seq
                last = message
                message_total += 1
            if last is not None:
                chat.last_message_id = last.id
                chat.last_message_at = last.created_at
                for member in members:
                    if member.user_id != last.sender_id:
                        member.unread_count = random.randint(0, 3)
            chat_total += 1

        # Three groups.
        groups = [
            ("Design crit", ["nadia", "lena", "iris", "yuki", "noor"], True),
            ("Weekend rides", ["mira", "finn", "sam", "hugo"], False),
            ("عکاسی تهران", ["parisa", "reza", "zahra", "sara"], False),
        ]
        for title, member_names, is_forum in groups:
            created = now - timedelta(days=random.randint(10, 90))
            owner = by_name[member_names[0]]
            chat = Chat(
                id=uuid7_at(created),
                kind=ChatKind.GROUP,
                title=title,
                about="Seeded demo group.",
                creator_id=owner.id,
                is_forum=is_forum,
                member_count=len(member_names),
                default_permissions=dict(DEFAULT_GROUP_PERMISSIONS),
                created_at=created,
                updated_at=created,
            )
            session.add(chat)
            await session.flush()
            members = [
                new_member(
                    chat.id,
                    by_name[name].id,
                    ChatMemberRole.OWNER if position == 0 else ChatMemberRole.MEMBER,
                    joined=created,
                )
                for position, name in enumerate(member_names)
            ]
            session.add_all(members)

            last = None
            for seq in range(1, random.randint(8, 20)):
                sender = by_name[random.choice(member_names)]
                sent = created + timedelta(hours=seq * random.uniform(1, 24))
                if sent > now:
                    break
                message = Message(
                    id=uuid7_at(sent),
                    chat_id=chat.id,
                    seq=seq,
                    sender_id=sender.id,
                    kind=MessageKind.TEXT,
                    body=random.choice(MESSAGES),
                    created_at=sent,
                    updated_at=sent,
                )
                session.add(message)
                chat.message_count = seq
                last = message
                message_total += 1
            if last is not None:
                chat.last_message_id = last.id
                chat.last_message_at = last.created_at
            chat_total += 1

        # Three channels.
        channels = [
            ("Astra Notes", "astranotes", "astra", CHANNEL_POSTS),
            ("Film Diary", "filmdiary", "reza", ["New roll developed.", "Portra vs Ektar, again."]),
            (
                "Type Weekly",
                "typeweekly",
                "yuki",
                ["Kerning pairs that ruin lives.", "Optical sizing explained."],
            ),
        ]
        for title, username, owner_name, channel_messages in channels:
            created = now - timedelta(days=random.randint(20, 150))
            owner = by_name[owner_name]
            chat = Chat(
                id=uuid7_at(created),
                kind=ChatKind.CHANNEL,
                title=title,
                username=username,
                about=f"{title} — official channel.",
                is_public=True,
                is_broadcast=True,
                creator_id=owner.id,
                default_permissions={**DEFAULT_GROUP_PERMISSIONS, "send_messages": False},
                created_at=created,
                updated_at=created,
            )
            session.add(chat)
            await session.flush()

            subscribers = [owner, *random.sample(users, random.randint(8, 16))]
            unique_subscribers = {u.id: u for u in subscribers}
            session.add_all(
                [
                    new_member(
                        chat.id,
                        subscriber.id,
                        (
                            ChatMemberRole.OWNER
                            if subscriber.id == owner.id
                            else ChatMemberRole.MEMBER
                        ),
                        joined=created,
                    )
                    for subscriber in unique_subscribers.values()
                ]
            )
            chat.member_count = len(unique_subscribers)

            last = None
            for seq, body in enumerate(channel_messages, start=1):
                sent = created + timedelta(days=seq * 3)
                if sent > now:
                    sent = now - timedelta(hours=seq)
                message = Message(
                    id=uuid7_at(sent),
                    chat_id=chat.id,
                    seq=seq,
                    sender_id=owner.id,
                    kind=MessageKind.TEXT,
                    body=body,
                    view_count=random.randint(200, 5000),
                    created_at=sent,
                    updated_at=sent,
                )
                session.add(message)
                chat.message_count = seq
                last = message
                message_total += 1
            if last is not None:
                chat.last_message_id = last.id
                chat.last_message_at = last.created_at
            chat_total += 1

        await session.flush()
        counts["chats"] = chat_total
        counts["messages"] = message_total

        # ---------------------------------------------------------- notifications
        from app.services.notifier import create as create_notification

        notification_total = 0
        for post in posts[:20]:
            actor = random.choice([u for u in users if u.id != post.author_id])
            notification = await create_notification(
                session,
                user_id=post.author_id,
                actor_id=actor.id,
                kind=NotificationKind.LIKE,
                target_type="post",
                target_id=post.id,
                deep_link=f"/p/{post.id}",
            )
            # ``create`` returns None when the recipient has muted this notification kind.
            if notification is not None:
                notification_total += 1
        counts["notifications"] = notification_total

        # ---------------------------------------------------------- commerce & flags
        session.add(
            Product(
                id=uuid7(),
                kind=ProductKind.CREATOR_SUBSCRIPTION,
                creator_id=by_name["lena"].id,
                name="Darkroom",
                description="Monthly contact sheets, process notes and unreleased frames.",
                price_minor=500,
                currency="USD",
                interval="month",
                benefits=["Monthly photo essay", "Behind the scenes", "Subscriber-only chat"],
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            Product(
                id=uuid7(),
                kind=ProductKind.PLATFORM_PLUS,
                name="Astra Plus",
                description="Higher upload limits, custom accents, detailed insights.",
                price_minor=399,
                currency="USD",
                interval="month",
                benefits=["4 GB uploads", "Custom accent gradients", "Full insights history"],
                created_at=now,
                updated_at=now,
            )
        )

        for key, description, enabled, flag_payload in [
            ("reels_tab", "Show the Reels tab in the tab bar", True, {}),
            ("live_streaming", "Enable live streaming (scaffold)", False, {}),
            ("ads_in_feed", "Inject ad slots into the ranked feed", False, {"every_n": 8}),
            (
                "feed_weights",
                "Hot-reloadable ranking weights — see ARCHITECTURE §4",
                True,
                {
                    "recency": settings.FEED_W_RECENCY,
                    "affinity": settings.FEED_W_AFFINITY,
                    "engagement": settings.FEED_W_ENGAGEMENT,
                    "seen_penalty": settings.FEED_W_SEEN_PENALTY,
                },
            ),
            ("paid_channels", "Allow subscription-gated channels", False, {}),
        ]:
            session.add(
                FeatureFlag(
                    id=uuid7(),
                    key=key,
                    description=description,
                    enabled=enabled,
                    rollout_percentage=100 if enabled else 0,
                    payload=flag_payload,
                    created_at=now,
                    updated_at=now,
                )
            )
        counts["feature_flags"] = 5
        counts["products"] = 2

    # ---------------------------------------------------------- fan-out
    # Run after the main transaction commits so the fan-out reads committed rows.
    async with session_scope() as session:
        from app.services.fanout import fanout_post

        result = await session.execute(select(Post.id).where(Post.state == PostState.PUBLISHED))
        pushed = 0
        for post_id in result.scalars().all():
            outcome = await fanout_post(session, post_id)
            pushed += outcome["pushed"]
        counts["feed_entries"] = pushed

    logger.info("seed.complete", **counts)
    return counts


async def main() -> None:
    try:
        counts = await seed()
    finally:
        await dispose_engines()

    if "skipped" in counts:
        print(f"Database already has {counts['skipped']} users — seeding skipped.")  # noqa: T201
        return

    print("\nAstraSocial seed data created:")  # noqa: T201
    for key, value in counts.items():
        print(f"  {key:16} {value}")  # noqa: T201
    print(  # noqa: T201
        "\nSign in with any of these usernames and the password below:\n"
        "  nadia   — verified creator, richest graph (start here)\n"
        "  omid    — Persian locale, RTL interface\n"
        "  astra   — staff account, can reach /api/v1/admin/*\n"
        "  lena    — creator with a subscription product\n"
        f"\n  password: {DEFAULT_PASSWORD}\n"
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
