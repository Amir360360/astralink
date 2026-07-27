"""Async engine, session factory and the read-replica routing hook.

Pooling notes:

* ``pool_size`` + ``max_overflow`` must be sized against PostgreSQL's ``max_connections``
  divided by the number of API processes. Twenty per worker with four workers is 80
  connections, which is comfortable for a default `max_connections = 100`.
* ``pool_pre_ping`` costs one cheap round trip per checkout and eliminates the class of
  errors where a connection died while idle behind a load balancer.
* ``asyncpg``'s statement cache is left on, but disabled when a pgbouncer-style pooler is
  detected, because prepared statements do not survive transaction-level pooling.
* Sessions use ``expire_on_commit=False`` so ORM objects stay usable after commit — vital
  when a handler commits and then serialises the object into the response.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import settings

_engine: AsyncEngine | None = None
_replica_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None
_replica_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def _connect_args() -> dict[str, Any]:
    url = str(settings.DATABASE_URL)
    if "asyncpg" not in url:
        return {}
    args: dict[str, Any] = {
        "server_settings": {
            "application_name": settings.APP_NAME,
            "jit": "off",  # JIT hurts short OLTP queries far more than it helps
        },
        "statement_cache_size": settings.DB_STATEMENT_CACHE_SIZE,
    }
    if "pgbouncer" in url or settings.DB_STATEMENT_CACHE_SIZE == 0:
        args["statement_cache_size"] = 0
    return args


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            str(settings.DATABASE_URL),
            echo=settings.DB_ECHO,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_recycle=settings.DB_POOL_RECYCLE_SECONDS,
            pool_pre_ping=True,
            connect_args=_connect_args(),
        )
    return _engine


def get_replica_engine() -> AsyncEngine:
    """Read-replica engine, falling back to the primary when none is configured."""
    global _replica_engine
    if settings.DATABASE_REPLICA_URL is None:
        return get_engine()
    if _replica_engine is None:
        _replica_engine = create_async_engine(
            str(settings.DATABASE_REPLICA_URL),
            echo=settings.DB_ECHO,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_recycle=settings.DB_POOL_RECYCLE_SECONDS,
            pool_pre_ping=True,
            connect_args=_connect_args(),
        )
    return _replica_engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(
            bind=get_engine(),
            expire_on_commit=False,
            autoflush=False,
            class_=AsyncSession,
        )
    return _sessionmaker


def get_replica_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _replica_sessionmaker
    if settings.DATABASE_REPLICA_URL is None:
        return get_sessionmaker()
    if _replica_sessionmaker is None:
        _replica_sessionmaker = async_sessionmaker(
            bind=get_replica_engine(),
            expire_on_commit=False,
            autoflush=False,
            class_=AsyncSession,
        )
    return _replica_sessionmaker


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, rolled back on any exception.

    The handler is responsible for calling ``commit()``. Making the dependency commit
    automatically hides transaction boundaries and makes "read your own write" behaviour
    surprising.
    """
    async with get_sessionmaker()() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def get_read_session() -> AsyncIterator[AsyncSession]:
    """Dependency for read-only endpoints; routes to the replica when configured."""
    async with get_replica_sessionmaker()() as session:
        yield session


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Transactional scope for workers and scripts, committing on clean exit."""
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def database_healthy() -> bool:
    try:
        async with get_sessionmaker()() as session:
            await session.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def dispose_engines() -> None:
    global _engine, _replica_engine, _sessionmaker, _replica_sessionmaker
    if _engine is not None:
        await _engine.dispose()
    if _replica_engine is not None:
        await _replica_engine.dispose()
    _engine = _replica_engine = None
    _sessionmaker = _replica_sessionmaker = None
