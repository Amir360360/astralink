"""Test fixtures.

The suite runs against a **real PostgreSQL** database, not SQLite. That is a deliberate choice:
roughly a third of the interesting behaviour here lives in partial indexes, `ON CONFLICT`
upserts, `tsvector` columns and JSONB — none of which SQLite reproduces. A test suite that passes
on a database you do not deploy is a test suite that tells you very little.

Schema is created once per session from the ORM metadata (faster than running migrations, and
migration correctness is checked separately by `test_migrations.py`). Each test runs in a
transaction that is rolled back, so tests are isolated and order-independent.
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import AsyncIterator

import pytest

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "test-secret-key-not-used-in-production-at-all")
os.environ.setdefault("SEARCH_ENABLED", "false")
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
os.environ.setdefault("LOG_LEVEL", "WARNING")
os.environ.setdefault("LOG_JSON", "false")
os.environ.setdefault("EMAIL_ENABLED", "false")
os.environ.setdefault(
    "DATABASE_URL",
    os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://astra:astra@127.0.0.1:5432/astrasocial_test",
    ),
)
# Argon2 at production cost makes a 60-test suite take minutes. Lower it here only.
os.environ.setdefault("ARGON2_TIME_COST", "1")
os.environ.setdefault("ARGON2_MEMORY_COST", "8192")

import httpx
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import settings
from app.core.security import hash_password
from app.db.base import utcnow
from app.models import (
    AccountStatus,
    Base,
    Chat,
    ChatKind,
    ChatMember,
    ChatMemberRole,
    Media,
    MediaKind,
    MediaState,
    User,
)
from app.models.chat import DEFAULT_ADMIN_RIGHTS, DEFAULT_GROUP_PERMISSIONS
from app.utils.ids import uuid7

TEST_PASSWORD = "test-passphrase-long-enough"


@pytest.fixture(scope="session")
async def engine() -> AsyncIterator[object]:
    """Session-scoped engine over a schema built by running the real Alembic migrations.

    Migrations rather than ``metadata.create_all()``, for two reasons:

    1. Migration 0002 adds generated ``tsvector`` columns and GIN indexes that the ORM metadata
       does not describe. Search code queries those columns, so a metadata-only schema would make
       search tests fail for reasons that have nothing to do with search.
    2. It means every test run also verifies that the migrations actually apply — which is the
       thing that will run in production.

    ``DROP SCHEMA ... CASCADE`` is used instead of ``downgrade base`` because the model graph
    contains a deliberate cycle (``users.avatar_media_id`` → ``medias.owner_id`` → ``users``)
    resolved with ``use_alter``; dropping the schema is immune to ordering.
    """
    import subprocess
    from pathlib import Path

    from sqlalchemy import text

    test_engine = create_async_engine(str(settings.DATABASE_URL), pool_pre_ping=True)
    async with test_engine.begin() as connection:
        await connection.execute(text("DROP SCHEMA public CASCADE"))
        await connection.execute(text("CREATE SCHEMA public"))
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    await test_engine.dispose()

    root = Path(__file__).resolve().parent.parent
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=root,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(root)},
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed:\n{completed.stdout}\n{completed.stderr}")

    test_engine = create_async_engine(str(settings.DATABASE_URL), pool_pre_ping=True)
    yield test_engine
    await test_engine.dispose()


@pytest.fixture
async def session(engine) -> AsyncIterator[AsyncSession]:
    """A session bound to a transaction that is always rolled back.

    Nesting the session inside an outer transaction means even code that calls ``commit()``
    (which most services do) leaves no trace once the outer transaction unwinds.
    """
    connection = await engine.connect()
    transaction = await connection.begin()
    maker = async_sessionmaker(bind=connection, expire_on_commit=False, autoflush=False)
    test_session = maker()
    try:
        yield test_session
    finally:
        await test_session.close()
        await transaction.rollback()
        await connection.close()


@pytest.fixture
async def client(engine) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client wired to the real app, with the DB dependency pointed at the test engine.

    No transaction wrapping here: the app manages its own sessions, so this fixture truncates
    afterwards instead. Slower, but it exercises the genuine request lifecycle.
    """
    from app.db.session import get_read_session, get_session
    from app.main import app

    maker = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    async def override() -> AsyncIterator[AsyncSession]:
        async with maker() as request_session:
            try:
                yield request_session
            except Exception:
                await request_session.rollback()
                raise

    app.dependency_overrides[get_session] = override
    app.dependency_overrides[get_read_session] = override

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", follow_redirects=True
    ) as test_client:
        yield test_client

    app.dependency_overrides.clear()

    # Truncate rather than drop: keeps the schema and the session-scoped engine intact.
    async with engine.begin() as connection:
        from sqlalchemy import text

        await connection.execute(
            text(
                "TRUNCATE "
                + ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
                + " CASCADE"
            )
        )


# ------------------------------------------------------------------ factories
async def make_user(
    session: AsyncSession,
    username: str,
    *,
    is_private: bool = False,
    is_staff: bool = False,
    status: AccountStatus = AccountStatus.ACTIVE,
    with_avatar: bool = False,
) -> User:
    user = User(
        id=uuid7(),
        username=username,
        username_lower=username.lower(),
        email=f"{username}@astrasocial.example",
        password_hash=hash_password(TEST_PASSWORD),
        display_name=username.title(),
        status=status,
        is_private=is_private,
        is_staff=is_staff,
        email_verified_at=utcnow(),
    )
    session.add(user)
    await session.flush()

    if with_avatar:
        media = await make_media(session, user)
        user.avatar_media_id = media.id
        await session.flush()
    return user


async def make_media(
    session: AsyncSession,
    owner: User,
    *,
    kind: MediaKind = MediaKind.IMAGE,
    state: MediaState = MediaState.READY,
) -> Media:
    media = Media(
        id=uuid7(),
        owner_id=owner.id,
        kind=kind,
        state=state,
        object_key=f"test/{uuid.uuid4().hex}.webp",
        bucket=settings.S3_BUCKET,
        mime_type="image/webp",
        declared_mime_type="image/webp",
        size_bytes=2048,
        width=1080,
        height=1350,
        blurhash="LEHV6nWB2yk8pyo0adR*.7kCMdnj",
        average_color="#7A8FA6",
        alt_text="Test image",
        exif_stripped=True,
        processed_at=utcnow(),
    )
    session.add(media)
    await session.flush()
    return media


async def make_post(
    session: AsyncSession,
    author: User,
    *,
    caption: str = "A test post #astra",
    visibility: str = "public",
    kind: str = "image",
):
    from app.models import PostKind, PostVisibility
    from app.services.posts import create_post

    media = await make_media(session, author)
    post = await create_post(
        session,
        author,
        kind=PostKind(kind),
        media=[{"media_id": media.id, "alt_text": "Test image"}],
        caption=caption,
        visibility=PostVisibility(visibility),
    )
    await session.flush()
    return post


async def make_direct_chat(
    session: AsyncSession, left: User, right: User
) -> tuple[Chat, ChatMember, ChatMember]:
    chat = Chat(
        id=uuid7(),
        kind=ChatKind.DIRECT,
        dm_key=Chat.make_dm_key(left.id, right.id),
        creator_id=left.id,
        member_count=2,
        default_permissions=dict(DEFAULT_GROUP_PERMISSIONS),
    )
    session.add(chat)
    await session.flush()

    members = []
    for user in (left, right):
        member = ChatMember(
            chat_id=chat.id,
            user_id=user.id,
            role=ChatMemberRole.MEMBER,
            joined_at=utcnow(),
        )
        session.add(member)
        members.append(member)
    await session.flush()
    return chat, members[0], members[1]


async def make_group(
    session: AsyncSession, owner: User, *members: User, is_forum: bool = False
) -> tuple[Chat, ChatMember]:
    chat = Chat(
        id=uuid7(),
        kind=ChatKind.GROUP,
        title="Test group",
        creator_id=owner.id,
        is_forum=is_forum,
        member_count=1 + len(members),
        default_permissions=dict(DEFAULT_GROUP_PERMISSIONS),
    )
    session.add(chat)
    await session.flush()

    owner_member = ChatMember(
        chat_id=chat.id,
        user_id=owner.id,
        role=ChatMemberRole.OWNER,
        admin_rights=dict(DEFAULT_ADMIN_RIGHTS),
        joined_at=utcnow(),
    )
    session.add(owner_member)
    for user in members:
        session.add(
            ChatMember(
                chat_id=chat.id,
                user_id=user.id,
                role=ChatMemberRole.MEMBER,
                joined_at=utcnow(),
            )
        )
    await session.flush()
    return chat, owner_member


async def login(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    """Register (via the API), verify, log in, and return an auth header."""
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "password": TEST_PASSWORD,
            "email": f"{username}@astrasocial.example",
            "display_name": username.title(),
        },
    )
    assert register.status_code in (201, 409), register.text

    # Consume the OTP directly: the delivery channel is out of scope for an API test.
    from sqlalchemy import select

    from app.db.session import get_sessionmaker
    from app.models import VerificationCode

    async with get_sessionmaker()() as helper:
        result = await helper.execute(select(User).where(User.username_lower == username.lower()))
        user = result.scalar_one()
        codes = await helper.execute(
            select(VerificationCode)
            .where(VerificationCode.user_id == user.id)
            .order_by(VerificationCode.created_at.desc())
        )
        code_row = codes.scalars().first()
        if code_row is not None and code_row.consumed_at is None:
            user.status = AccountStatus.ACTIVE
            user.email_verified_at = utcnow()
            code_row.consumed_at = utcnow()
            await helper.commit()

    response = await client.post(
        "/api/v1/auth/login", json={"identifier": username, "password": TEST_PASSWORD}
    )
    assert response.status_code == 200, response.text
    token = response.json()["tokens"]["access_token"]
    return {"Authorization": f"Bearer {token}"}
