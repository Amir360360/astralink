"""Declarative base, shared column types and reusable mixins.

Conventions that hold across every table:

* **Primary keys are time-ordered UUIDs** (``uuid7``) — opaque to the outside world but
  index-local on insert, and usable directly as a keyset cursor.
* **Timestamps are ``TIMESTAMPTZ``**, always UTC. A naive timestamp column is a bug waiting
  for a daylight-saving transition.
* **Soft deletion via ``deleted_at``**, paired with *partial* indexes
  (``WHERE deleted_at IS NULL``) so the hot index only contains live rows.
* **Enums are stored as VARCHAR with a CHECK constraint**, not as native PostgreSQL enum
  types. Adding a value to a native enum requires ``ALTER TYPE`` which cannot run inside a
  transaction alongside other DDL on older versions; a CHECK constraint is a plain migration.
* A **naming convention** is registered on the metadata so Alembic generates stable,
  predictable constraint names instead of database-assigned ones.
"""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar, TypeVar, cast

from sqlalchemy import (
    BigInteger,
    CursorResult,
    DateTime,
    MetaData,
    Result,
    String,
    func,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column
from sqlalchemy.types import JSON, TypeDecorator

from app.utils.ids import uuid7

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

EnumT = TypeVar("EnumT", bound=enum.Enum)


class JSONBOrJSON(TypeDecorator):
    """``JSONB`` on PostgreSQL, plain ``JSON`` elsewhere.

    Keeps the test suite able to run against SQLite for fast unit tests while production
    gets JSONB's binary storage and GIN indexability.
    """

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(JSONB())
        return dialect.type_descriptor(JSON())


class GUID(TypeDecorator):
    """UUID column that degrades to ``CHAR(32)`` on non-PostgreSQL backends."""

    impl = String
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PGUUID(as_uuid=True))
        return dialect.type_descriptor(String(36))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        if dialect.name == "postgresql":
            return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
        return str(value)

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        if value is None or isinstance(value, uuid.UUID):
            return value
        return uuid.UUID(str(value))


def string_enum(enum_class: type[EnumT], name: str) -> SAEnum:
    """VARCHAR-backed enum with a CHECK constraint (see module docstring)."""
    return SAEnum(
        enum_class,
        name=name,
        native_enum=False,
        length=48,
        values_callable=lambda cls: [member.value for member in cls],
        validate_strings=True,
    )


def utcnow() -> datetime:
    return datetime.now(tz=UTC)


def rows_affected(result: Result[Any]) -> int:
    """How many rows a Core INSERT/UPDATE/DELETE actually touched.

    ``AsyncSession.execute`` is typed as returning ``Result``, which has no ``rowcount`` —
    only the ``CursorResult`` that DML really produces does. Rather than sprinkling casts at
    every call site, funnel them through here. The ``or 0`` guards the DBAPI's right to
    report ``-1`` as "unknown" on drivers that cannot count.
    """
    return max(int(cast("CursorResult[Any]", result).rowcount or 0), 0)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSONBOrJSON,
        list[str]: JSONBOrJSON,
        uuid.UUID: GUID,
        datetime: DateTime(timezone=True),
        int: BigInteger,
    }

    @declared_attr.directive
    def __tablename__(cls) -> str:  # noqa: N805
        """``ChatMember`` → ``chat_members``. Explicit ``__tablename__`` still wins."""
        name = cls.__name__
        snake = "".join(f"_{ch.lower()}" if ch.isupper() else ch for ch in name).lstrip("_")
        if snake.endswith(("s", "x", "z", "ch", "sh")):
            return f"{snake}es"
        if snake.endswith("y") and snake[-2:-1] not in "aeiou":
            return f"{snake[:-1]}ies"
        return f"{snake}s"

    def __repr__(self) -> str:
        identifier = getattr(self, "id", None)
        return f"<{type(self).__name__} {identifier}>"


class UUIDPrimaryKey:
    """Time-ordered UUID primary key generated in Python, not by the database.

    Generating client-side means the application knows the ID *before* the INSERT, which
    lets it build related rows (media, entities, feed entries) in the same flush without a
    round trip to read back a sequence value.
    """

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid7)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
        onupdate=utcnow,
    )


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    def soft_delete(self) -> None:
        if self.deleted_at is None:
            self.deleted_at = utcnow()
