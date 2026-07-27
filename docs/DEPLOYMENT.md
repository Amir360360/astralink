# AstraSocial — Deployment

---

## 1. Locally, in one command

```bash
git clone <repo> && cd astrasocial
cp .env.example .env
docker compose up --build
```

That is it. The `migrate` service applies migrations and seeds demo data before the API
starts, and everything that needs the schema waits on it — which removes the classic race
where the API boots first and crashes on a missing table.

| Service | URL |
| --- | --- |
| Frontend | http://localhost:3000 |
| API docs | http://localhost:8000/docs |
| Legacy UI | http://localhost:8080 |
| Behind Nginx | http://localhost |
| MinIO console | http://localhost:9001 |
| Meilisearch | http://localhost:7700 |

**Seeded credentials** — password `astra-demo-passphrase` for all of them:

| Username | Why |
| --- | --- |
| `nadia` | Verified creator, richest graph — start here |
| `omid` | Persian locale, so the UI loads in RTL |
| `astra` | Staff account, can reach `/api/v1/admin/*` |
| `lena` | Creator with a subscription product |

---

## 2. Locally, without Docker

Useful when iterating on the backend, since reload is instant.

```bash
make install            # virtualenv + npm install
make services           # Postgres, Redis, MinIO, Meilisearch in Docker
make migrate seed
make dev                # uvicorn --reload on :8000
```

Then, in separate shells:

```bash
make dev-frontend       # Next.js on :3000
make worker             # Celery worker
make beat               # Celery scheduler
make dev-legacy         # zero-build fallback UI on :8080
```

The API also runs with a bare `uvicorn app.main:app --reload` from `backend/`, provided
`DATABASE_URL` and `REDIS_URL` point somewhere real.

---

## 3. Configuration

Everything comes from the environment; `.env.example` is the annotated template. The values
that must change for production:

| Variable | Why |
| --- | --- |
| `SECRET_KEY` | Signs every JWT. `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `POSTGRES_PASSWORD` | — |
| `MINIO_ROOT_PASSWORD` / `S3_SECRET_KEY` | — |
| `MEILI_MASTER_KEY` | — |
| `CORS_ORIGINS` | Explicit allowlist; a wildcard is refused in production |
| `TRUSTED_HOSTS` | Blocks Host-header attacks |
| `ENVIRONMENT=production` | Enables the placeholder-secret guard |

The app **will not start** in production with a placeholder secret or a wildcard CORS origin.
That is deliberate: "we'll rotate the secrets before launch" fails silently, and a boot
failure does not.

---

## 4. Production topology

```mermaid
graph TB
    LB["Load balancer / CDN<br/>TLS · HTTP/2 · static edge cache"]
    subgraph "Application tier (stateless, autoscaled)"
        N1[nginx + api ×N]
    end
    subgraph "Worker tier"
        W1["worker: default, fanout"]
        W2["worker-media: FFmpeg, CPU-bound"]
        B["beat ×1 (singleton)"]
    end
    subgraph "Data tier"
        PG[("PostgreSQL 16<br/>primary + replica")]
        R[("Redis 7<br/>primary + replica")]
        S3[("S3 / MinIO")]
        MS[("Meilisearch")]
    end
    LB --> N1
    N1 --> PG & R & S3 & MS
    N1 -.->|"enqueue"| R
    R --> W1 & W2
    B --> R
    W1 & W2 --> PG & S3 & MS
```

### Sizing

| Tier | Guidance |
| --- | --- |
| `api` | `2 × cores + 1` Gunicorn workers. Stateless, so scale on CPU or p95 latency. |
| `worker` | Scale on queue depth. `--concurrency=4` for I/O-bound tasks. |
| `worker-media` | **Separate pool.** `--concurrency=2` and a CPU-heavy node class. |
| `beat` | **Exactly one.** Two would double-fire every scheduled task. |
| PostgreSQL | `max_connections ≥ api_replicas × 30`. Start at 4 vCPU / 16 GB. |
| Redis | 2 GB with `volatile-lru`. |

**Why the media worker is separate.** FFmpeg can hold a process for minutes on a long video.
Sharing a pool with notification delivery means one 4K upload delays everyone's push
notifications. Separate queues, separate pools, separate node class.

**Why `volatile-lru` and not `allkeys-lru`.** `allkeys` would happily evict the Celery queue
under memory pressure, silently losing background jobs. `volatile-lru` only evicts keys that
carry a TTL — caches and presence — which is precisely the set that is safe to lose.

---

## 5. TLS

`nginx/nginx.conf` ships with the HTTPS block commented out so the stack works on plain HTTP
locally without editing files. To enable it:

```bash
docker run --rm -v certbot-etc:/etc/letsencrypt -v certbot-www:/var/www/certbot \
  certbot/certbot certonly --webroot -w /var/www/certbot -d astrasocial.example
```

Then uncomment the `listen 443 ssl` server block and the HTTP→HTTPS redirect. The
configuration already sets TLS 1.2/1.3 only, disables session tickets (they weaken forward
secrecy), and enables OCSP stapling.

---

## 6. First deployment

```bash
# 1. Schema. Idempotent; safe to run from any node.
docker compose run --rm migrate alembic upgrade head

# 2. Search index. Derived data, so this is a rebuild rather than a migration.
docker compose exec api python -c \
  "from app.workers.tasks import reindex_everything; reindex_everything()"

# 3. Object storage.
docker compose run --rm minio-init

# 4. A staff account. There is no default admin, on purpose.
docker compose exec api python - <<'PY'
import asyncio
from sqlalchemy import select
from app.db.session import session_scope
from app.models import User

async def main():
    async with session_scope() as s:
        user = (await s.execute(
            select(User).where(User.username_lower == "your-username")
        )).scalar_one()
        user.is_staff = True
        print(f"{user.username} is now staff")

asyncio.run(main())
PY
```

There is no seeded admin password in production. A default admin credential is a backdoor
that someone always forgets to remove.

---

## 7. Subsequent deployments

Use `scripts/migrate.sh` rather than bare `alembic upgrade head`. It adds the three steps
that are easy to skip and expensive to have skipped:

```bash
./scripts/migrate.sh --dry-run   # print the SQL, change nothing
./scripts/migrate.sh             # plan → confirm → backup → migrate
./scripts/migrate.sh --yes       # non-interactive, for CI
```

1. Prints the SQL first, so a human can see what is about to run.
2. Takes a backup, and refuses to proceed if the backup fails.
3. Sets `lock_timeout=10s`. A migration needing `ACCESS EXCLUSIVE` on a large busy table will
   otherwise queue behind live queries and then block every new one — the classic "the deploy
   took the site down" incident. Failing fast is far better.

### Rolling deploys

The API is stateless, so a rolling replacement works. Two constraints:

* **Migrations must be backwards-compatible for one release.** During a rollout both the old
  and new code are live. Add a column, deploy code that writes it, *then* deploy code that
  requires it — never both at once.
* **Drain WebSockets.** On shutdown the app closes every socket (`manager.close_all()`) so
  clients reconnect to a healthy pod immediately rather than waiting out a heartbeat timeout.
  Allow ~10 seconds of grace.

---

## 8. Health and monitoring

| Endpoint | Purpose |
| --- | --- |
| `GET /healthz` | **Liveness.** Touches no dependency. |
| `GET /readyz` | **Readiness.** Reports per-dependency status. |
| `GET /metrics` | Prometheus exposition. |

The split matters. A liveness probe that fails because Redis is slow will have Kubernetes
restart a perfectly healthy process — turning a dependency blip into an outage. `/healthz`
therefore checks nothing but "the process can serve a request".

`/readyz` distinguishes **required** from **degraded**: PostgreSQL is fatal; Redis, search and
object storage report `degraded` because the app still serves reads and writes without them.

```json
{"status":"degraded","version":"1.0.0",
 "checks":{"database":true,"redis":true,"storage":false,"search":true},
 "degraded":["storage"]}
```

Route metrics are labelled with the **route template** (`/api/v1/posts/{post_id}`), never the
raw path. Labelling by raw path creates one time series per post ID — an unbounded label set,
and the classic way to destroy a Prometheus instance.

### Alerts worth having

| Alert | Threshold | Why |
| --- | --- | --- |
| `astra_http_request_duration_seconds{quantile=0.95} > 0.5` | 5 min | Latency regression |
| `rate(astra_http_requests_total{status=~"5.."}[5m]) > 0.01` | 5 min | Error budget |
| Celery queue depth > 10 000 | 10 min | Workers cannot keep up |
| `astra_ws_dropped_frames` increasing | 15 min | Backpressure — clients are behind |
| `media_failed` rising | — | Transcode pipeline broken |
| `reports_backlog_hours > 24` | — | Moderation queue starved |
| Replication lag > 30 s | 5 min | Read replica serving stale data |

---

## 9. Backups

```bash
./scripts/backup.sh              # dump + verify by restoring
KEEP_DAYS=30 ./scripts/backup.sh
```

Two properties that separate a backup from a false sense of security:

* **Every dump is verified** by restoring it into a scratch database and counting rows. An
  unverified backup is a hypothesis, and the moment you discover it was wrong is the worst
  possible moment.
* **Custom format** (`-Fc`), not plain SQL: compressed, and `pg_restore` can do a parallel or
  selective restore. Plain SQL can only be replayed serially.

A SHA-256 checksum accompanies each dump so a later restore can prove the file is the one that
was written rather than one that bit-rotted in cold storage.

**What needs backing up:** PostgreSQL (source of truth) and object storage (media). Redis and
Meilisearch are derived — Redis has documented recomputation paths for every key, and the
search index rebuilds from PostgreSQL.

Suggested schedule: hourly WAL archiving for point-in-time recovery, nightly verified full
dump, 30-day retention, and a **quarterly restore drill into a scratch environment**. A backup
you have never restored is a backup you do not have.

---

## 10. Scaling notes

**API** — stateless. Scale horizontally. WebSockets work across replicas because delivery goes
through Redis Pub/Sub, not process memory.

**Read replicas** — set `DATABASE_REPLICA_URL` and the endpoints declared with
`ReadSessionDep` route there; everything else stays on the primary. Today that is **two
endpoints** (`GET /explore/trending`, `GET /explore/topics/{slug}`), because most `GET` handlers
perform an incidental write — viewing a story registers the view, reading a chat advances the
last-read marker, loading the feed records what was seen — and would fail against a read-only
replica. Widening the set is an endpoint-by-endpoint audit, tracked in
[`ROADMAP.md`](./ROADMAP.md) §5.3. Watch replication lag regardless: a user who posts and then
does not see their own post is reading a stale replica.

**Feed fan-out** — `FANOUT_CELEBRITY_THRESHOLD` is the crossover between push-on-write and
pull-on-read. Lower it if writes dominate, raise it if reads dominate. It is a runtime knob
because the right value depends on actual traffic shape, not on theory.

**PostgreSQL partitioning** — `post_views`, `feed_entries` and `messages` grow fastest and are
naturally range-partitionable by `created_at`. Not implemented; noted in ROADMAP.

**Media** — put a CDN in front of object storage. Avatars and channel photos are deliberately
unsigned so they are edge-cacheable; signed URLs are only used where content is private.

---

## 11. Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| API exits at boot with "PostgreSQL is unreachable" | `DATABASE_URL` wrong, or the DB is not healthy yet. Deliberately fatal. |
| `readyz` shows `storage: false` | MinIO not up, or `minio-init` never ran. |
| Media stuck in `processing` | `worker-media` is down, or FFmpeg is missing from the image. |
| Search returns nothing, `engine: "postgres"` | Meilisearch down. Working as designed — the fallback is serving. |
| WebSocket disconnects every 60 s | A proxy in front of Nginx with a low `proxy_read_timeout`. |
| 403 `csrf_failed` on an API call | A cookie session without `X-CSRF-Token`. Bearer-token clients are exempt. |
| Uploads fail at 1 MB | `client_max_body_size` at some intermediate proxy. |
| Counters look wrong | Run `POST /api/v1/users/{id}/reconcile`, or wait for the nightly reconciler. |
| Everyone logged out at once | Refresh-token reuse detection fired. Check the audit log for `auth.refresh_reuse_detected`. |

Logs are JSON with a `request_id` that the app echoes as `X-Request-ID` and Nginx logs too, so
an Nginx line, an application line and an audit entry all join on one value.
