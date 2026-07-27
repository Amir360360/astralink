"""Full-text search columns and trigram indexes.

Meilisearch is the primary search engine, but it is a *derived* store: if it is down or
mid-reindex, search must still work. These PostgreSQL indexes are that fallback, and they are
also what powers the cheap in-chat message search where round-tripping to a separate engine
would add latency for no benefit.

Three things happen here:

1. A **generated ``tsvector`` column** on posts and messages. Generated (``STORED``) rather
   than maintained by a trigger, so it cannot drift from the source text, and cannot be
   forgotten by an UPDATE that bypasses the ORM.
2. **GIN indexes** on those vectors. GIN is the right choice for text search: it indexes each
   lexeme, so ``@@`` queries are index scans.
3. **Trigram GIN indexes** on usernames and display names, which is what makes
   ``username ILIKE '%foo%'`` fast — a plain B-tree cannot help a leading wildcard.

Revision ID: 0002_search
Revises: 0001_initial
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_search"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 'simple' rather than 'english': social copy is multilingual, and English stemming
    # mangles Persian. Language-aware stemming is Meilisearch's job.
    op.execute("""
        ALTER TABLE posts
        ADD COLUMN caption_tsv tsvector
        GENERATED ALWAYS AS (to_tsvector('simple', coalesce(caption, ''))) STORED
        """)
    op.execute("CREATE INDEX ix_posts_caption_tsv ON posts USING GIN (caption_tsv)")

    op.execute("""
        ALTER TABLE messages
        ADD COLUMN body_tsv tsvector
        GENERATED ALWAYS AS (to_tsvector('simple', coalesce(body, ''))) STORED
        """)
    op.execute("""
        CREATE INDEX ix_messages_body_tsv ON messages USING GIN (body_tsv)
        WHERE state <> 'deleted'
        """)

    op.execute("""
        ALTER TABLE comments
        ADD COLUMN body_tsv tsvector
        GENERATED ALWAYS AS (to_tsvector('simple', coalesce(body, ''))) STORED
        """)
    op.execute("CREATE INDEX ix_comments_body_tsv ON comments USING GIN (body_tsv)")

    # Trigram indexes for substring autocomplete.
    op.execute(
        "CREATE INDEX ix_users_username_trgm ON users USING GIN (username_lower gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_users_display_name_trgm ON users USING GIN (display_name gin_trgm_ops)"
    )
    op.execute("CREATE INDEX ix_hashtags_tag_trgm ON hashtags USING GIN (tag gin_trgm_ops)")
    op.execute(
        "CREATE INDEX ix_chats_title_trgm ON chats USING GIN (title gin_trgm_ops) "
        "WHERE deleted_at IS NULL"
    )

    # Covering index for the chat-list query: fetch ordering and unread state from the index
    # alone, so PostgreSQL can answer with an index-only scan.
    op.execute("""
        CREATE INDEX ix_chat_members_list_cover
        ON chat_members (user_id, is_pinned DESC, chat_id)
        INCLUDE (unread_count, muted_until, is_archived)
        WHERE role NOT IN ('left', 'banned')
        """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_chat_members_list_cover")
    op.execute("DROP INDEX IF EXISTS ix_chats_title_trgm")
    op.execute("DROP INDEX IF EXISTS ix_hashtags_tag_trgm")
    op.execute("DROP INDEX IF EXISTS ix_users_display_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_users_username_trgm")
    op.execute("DROP INDEX IF EXISTS ix_comments_body_tsv")
    op.execute("ALTER TABLE comments DROP COLUMN IF EXISTS body_tsv")
    op.execute("DROP INDEX IF EXISTS ix_messages_body_tsv")
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS body_tsv")
    op.execute("DROP INDEX IF EXISTS ix_posts_caption_tsv")
    op.execute("ALTER TABLE posts DROP COLUMN IF EXISTS caption_tsv")
