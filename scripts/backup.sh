#!/usr/bin/env bash
# ==============================================================================
# Database backup.
#
# Two properties that separate a backup from a false sense of security:
#
# · **Verified.** Every dump is immediately restored into a scratch database and row-counted.
#   An unverified backup is a hypothesis, and the moment you discover it was wrong is the
#   worst possible moment.
# · **Custom format** (`-Fc`), not plain SQL: it is compressed, and `pg_restore` can do a
#   parallel or selective restore from it. Plain SQL can only be replayed serially.
#
#   ./scripts/backup.sh                 # dump + verify
#   ./scripts/backup.sh --no-verify     # dump only (faster)
#   KEEP_DAYS=14 ./scripts/backup.sh    # change retention
# ==============================================================================
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-./backups}"
KEEP_DAYS="${KEEP_DAYS:-7}"
VERIFY=1
[[ "${1:-}" == "--no-verify" ]] && VERIFY=0

DB_HOST="${PGHOST:-localhost}"
DB_PORT="${PGPORT:-5432}"
DB_USER="${PGUSER:-astra}"
DB_NAME="${PGDATABASE:-astrasocial}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$BACKUP_DIR"
DUMP="$BACKUP_DIR/astrasocial-$STAMP.dump"

echo "→ dumping $DB_NAME to $DUMP"
pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
  --format=custom --compress=6 --no-owner --no-privileges --verbose \
  --file="$DUMP" 2> "$BACKUP_DIR/astrasocial-$STAMP.log"

SIZE=$(du -h "$DUMP" | cut -f1)
echo "→ wrote $SIZE"

# A checksum lets a later restore prove the file is the one that was written, rather than
# one that silently bit-rotted in cold storage.
sha256sum "$DUMP" > "$DUMP.sha256"

if [[ "$VERIFY" == "1" ]]; then
  SCRATCH="astrasocial_verify_$$"
  echo "→ verifying by restoring into $SCRATCH"
  createdb -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" "$SCRATCH"

  # shellcheck disable=SC2064
  trap "dropdb -h '$DB_HOST' -p '$DB_PORT' -U '$DB_USER' --if-exists '$SCRATCH' >/dev/null 2>&1 || true" EXIT

  pg_restore -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$SCRATCH" \
    --no-owner --no-privileges --jobs=4 "$DUMP" > /dev/null 2>&1

  # Row counts, not just "did it restore" — a dump can restore an empty schema perfectly.
  read -r USERS POSTS MESSAGES <<< "$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$SCRATCH" -tAc \
    "SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM posts), (SELECT count(*) FROM messages);" \
    | tr '|' ' ')"

  echo "→ restored: ${USERS} users, ${POSTS} posts, ${MESSAGES} messages"
  if [[ "${USERS:-0}" -eq 0 ]]; then
    echo "✗ verification failed: the restored database has no users" >&2
    exit 1
  fi
  echo "✓ backup verified"
fi

echo "→ pruning dumps older than $KEEP_DAYS days"
find "$BACKUP_DIR" -name 'astrasocial-*.dump*' -type f -mtime "+$KEEP_DAYS" -print -delete
find "$BACKUP_DIR" -name 'astrasocial-*.log' -type f -mtime "+$KEEP_DAYS" -delete

echo ""
echo "Restore with:"
echo "  pg_restore -h HOST -U $DB_USER -d TARGET --no-owner --jobs=4 $DUMP"
