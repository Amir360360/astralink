#!/usr/bin/env bash
# ==============================================================================
# Production-safe migration wrapper.
#
# `alembic upgrade head` is one command; deploying a schema change safely is not. This adds
# the three steps that are easy to skip and expensive to have skipped:
#
# 1. **Show the plan first.** Print the SQL (`--sql`) so a human can see what is about to
#    run before it runs.
# 2. **Take a backup.** Non-negotiable for anything destructive.
# 3. **Refuse a long lock.** A migration that needs an ACCESS EXCLUSIVE lock on a large,
#    busy table will queue behind live queries and then block every new one — the classic
#    "the deploy took the site down" incident. lock_timeout makes it fail fast instead.
#
#   ./scripts/migrate.sh              # plan, confirm, migrate
#   ./scripts/migrate.sh --yes        # non-interactive (CI)
#   ./scripts/migrate.sh --dry-run    # plan only
# ==============================================================================
set -euo pipefail

cd "$(dirname "$0")/.."
BACKEND_DIR="backend"
ALEMBIC="${ALEMBIC:-alembic}"
AUTO_YES=0
DRY_RUN=0

for arg in "$@"; do
  case "$arg" in
    --yes|-y) AUTO_YES=1 ;;
    --dry-run) DRY_RUN=1 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

cd "$BACKEND_DIR"
export PYTHONPATH="${PYTHONPATH:-.}"

CURRENT=$($ALEMBIC current 2>/dev/null | tail -1 || echo "none")
HEAD=$($ALEMBIC heads 2>/dev/null | tail -1 || echo "unknown")

echo "current revision: $CURRENT"
echo "target revision:  $HEAD"

if [[ "$CURRENT" == *"$(echo "$HEAD" | awk '{print $1}')"* ]]; then
  echo "✓ already at head, nothing to do"
  exit 0
fi

echo ""
echo "── SQL that will be executed ─────────────────────────────────────────"
$ALEMBIC upgrade head --sql 2>/dev/null || echo "(offline SQL generation unavailable)"
echo "──────────────────────────────────────────────────────────────────────"

if [[ "$DRY_RUN" == "1" ]]; then
  echo "dry run: stopping before applying"
  exit 0
fi

if [[ "$AUTO_YES" != "1" ]]; then
  read -r -p "Apply these migrations? [y/N] " reply
  [[ "$reply" =~ ^[Yy]$ ]] || { echo "aborted"; exit 1; }
fi

if [[ "${SKIP_BACKUP:-0}" != "1" ]]; then
  echo "→ taking a backup first"
  bash ../scripts/backup.sh --no-verify || {
    echo "✗ backup failed — refusing to migrate. Set SKIP_BACKUP=1 to override." >&2
    exit 1
  }
fi

# Fail after 10s rather than queueing behind live traffic and blocking everything after it.
export PGOPTIONS="-c lock_timeout=10s -c statement_timeout=300s"

echo "→ applying"
$ALEMBIC upgrade head

echo "✓ now at: $($ALEMBIC current | tail -1)"
