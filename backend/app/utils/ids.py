"""Time-ordered UUID generation (UUIDv7-shaped).

A random UUIDv4 primary key destroys B-tree locality: every insert lands in a random
leaf page, so the index never stays in cache. A sequential integer keeps locality but
leaks how many rows exist and invites enumeration.

UUIDv7 gives both: the high 48 bits are a millisecond Unix timestamp, so freshly
generated keys sort next to each other and inserts append to the right-hand edge of the
index, while the remaining 74 bits are random so keys stay unguessable.

Because the timestamp is embedded, a UUID also works directly as a keyset-pagination
cursor: ``id < :cursor`` is equivalent to "older than", with no separate sort column.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import UTC, datetime

_UNIX_TS_MS_BITS = 48


def uuid7() -> uuid.UUID:
    """Generate a UUIDv7: 48-bit millisecond timestamp + 74 bits of randomness."""
    timestamp_ms = int(time.time() * 1000) & ((1 << _UNIX_TS_MS_BITS) - 1)
    random_bytes = os.urandom(10)

    value = timestamp_ms << 80
    value |= 0x7 << 76  # version 7
    value |= (random_bytes[0] & 0x0F) << 72
    value |= random_bytes[1] << 64
    value |= 0b10 << 62  # RFC 4122 variant
    value |= (random_bytes[2] & 0x3F) << 56
    for index, byte in enumerate(random_bytes[3:10]):
        value |= byte << (48 - index * 8)

    return uuid.UUID(int=value & ((1 << 128) - 1))


def uuid7_at(moment: datetime) -> uuid.UUID:
    """A UUIDv7 whose timestamp is ``moment`` — used by the seeder to backdate rows."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    timestamp_ms = int(moment.timestamp() * 1000) & ((1 << _UNIX_TS_MS_BITS) - 1)
    random_bytes = os.urandom(10)

    value = timestamp_ms << 80
    value |= 0x7 << 76
    value |= (random_bytes[0] & 0x0F) << 72
    value |= random_bytes[1] << 64
    value |= 0b10 << 62
    value |= (random_bytes[2] & 0x3F) << 56
    for index, byte in enumerate(random_bytes[3:10]):
        value |= byte << (48 - index * 8)
    return uuid.UUID(int=value & ((1 << 128) - 1))


def timestamp_of(value: uuid.UUID) -> datetime:
    """Recover the creation instant encoded in a UUIDv7."""
    timestamp_ms = value.int >> 80
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC)


def short_code(length: int = 10) -> str:
    """URL-safe opaque code for invite links, highlight slugs and share URLs."""
    alphabet = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(alphabet[b % len(alphabet)] for b in os.urandom(length))
