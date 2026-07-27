# AstraSocial — Architecture

AstraSocial is a hybrid social network: an Instagram-style media graph (posts, carousels,
reels, stories, explore) fused with a Telegram-style realtime messaging system (DMs, groups,
channels, topics, bots, calls). This document describes how the pieces fit together, why the
boundaries are drawn where they are, and which decisions were made deliberately.

---

## 1. System overview

```mermaid
graph TB
    subgraph Clients
        WEB["Next.js 15 PWA<br/>(React 19, RSC)"]
        LEG["legacy_ui<br/>(Jinja2 + HTMX)"]
    end

    subgraph Edge
        NGINX["Nginx<br/>TLS · HTTP/2 · gzip/brotli<br/>WS upgrade · static cache"]
    end

    subgraph Application
        API["FastAPI (async)<br/>Gunicorn + Uvicorn workers"]
        WS["WebSocket gateway<br/>(same process, /ws)"]
        WORKER["Celery workers<br/>media · fanout · notify"]
        BEAT["Celery beat<br/>periodic cleanup"]
    end

    subgraph Data
        PG[("PostgreSQL 16<br/>source of truth")]
        REDIS[("Redis 7<br/>cache · pubsub · presence<br/>rate limit · broker")]
        S3[("MinIO / S3<br/>media objects")]
        MEILI[("Meilisearch<br/>users · posts · messages")]
    end

    WEB --> NGINX
    LEG --> NGINX
    NGINX --> API
    NGINX -.->|"upgrade"| WS
    API --> PG
    API --> REDIS
    API --> MEILI
    API -->|"presign"| S3
    WS <--> REDIS
    API -->|"enqueue"| REDIS
    REDIS --> WORKER
    BEAT --> REDIS
    WORKER --> PG
    WORKER --> S3
    WORKER --> MEILI
    WORKER -->|"publish"| REDIS
```

### Request lifecycle (read path)

1. Nginx terminates TLS, negotiates HTTP/2, and serves compressed static assets directly.
2. FastAPI middleware chain runs in order: request-ID → structured access log → security
   headers → CORS → rate limit → route.
3. The route resolves an authenticated principal from the `Authorization: Bearer` header
   (or the `astra_session` cookie for the legacy UI) and loads the `CurrentUser` dependency.
4. Handlers call into `app/services/*`. Services own business rules; routers own HTTP shape.
   No SQL lives in a router.
5. Reads consult Redis first (`app/services/cache.py`), fall back to PostgreSQL, and
   backfill the cache with a jittered TTL to avoid stampedes.

### Write lifecycle

1. The handler validates input with a Pydantic v2 schema and performs an object-level
   permission check (`app/core/permissions.py`) — never a "trust the ID" lookup.
2. The mutation runs inside a single `AsyncSession` transaction.
3. Side effects are **not** performed inline. They are appended to an outbox-style task list
   and enqueued after commit: feed fan-out, search indexing, notification delivery, media
   transcode, counter roll-up.
4. Realtime consumers learn about the change through Redis Pub/Sub, which the WebSocket
   gateway bridges to connected sockets.

---

## 2. Why this shape

**One FastAPI process serves both HTTP and WebSocket.** Splitting them would double the
deploy surface for no benefit at this scale; both are asyncio and share the connection pool,
auth code, and permission layer. Horizontal scaling still works because socket-to-socket
communication goes through Redis Pub/Sub rather than in-process memory (see §5).

**PostgreSQL is the only source of truth.** Redis, Meilisearch, and the object store are all
derived and rebuildable. `scripts/reindex.py` can rebuild the entire search index from
PostgreSQL, and every Redis key has a documented recomputation path in
[`PERFORMANCE.md`](./PERFORMANCE.md). This means a Redis flush is a latency event, not a
data-loss event.

**Celery, not in-request background tasks.** FastAPI's `BackgroundTasks` runs in the API
process, which means a slow FFmpeg job would starve the event loop and a deploy would lose
the work. Celery gives durability and isolation. Media transcoding is CPU-bound and must
never share a process with the request path.

---

## 3. Data model

```mermaid
erDiagram
    USER ||--o{ DEVICE_SESSION : "has"
    USER ||--o{ FOLLOW : "follows"
    USER ||--o{ BLOCK : "blocks"
    USER ||--o{ POST : "authors"
    USER ||--o{ COMMENT : "writes"
    USER ||--o{ LIKE : "gives"
    USER ||--o{ SAVE : "saves"
    USER ||--o{ STORY : "posts"
    USER ||--o{ CHAT_MEMBER : "joins"
    USER ||--o{ MESSAGE : "sends"
    USER ||--o{ NOTIFICATION : "receives"
    USER ||--o{ REPORT : "files"
    USER ||--o{ BOT : "owns"

    POST ||--o{ MEDIA : "contains"
    POST ||--o{ COMMENT : "has"
    POST ||--o{ LIKE : "receives"
    POST ||--o{ SAVE : "collected in"
    POST }o--o{ HASHTAG : "tagged"
    POST ||--o{ POST_MENTION : "mentions"
    POST ||--o{ FEED_ENTRY : "fans out to"

    COMMENT ||--o{ COMMENT : "replies"
    COMMENT ||--o{ LIKE : "receives"

    STORY ||--o{ STORY_VIEW : "viewed by"
    STORY ||--o{ MEDIA : "contains"

    CHAT ||--o{ CHAT_MEMBER : "membership"
    CHAT ||--o{ MESSAGE : "contains"
    CHAT ||--o{ CHAT_TOPIC : "forum topics"
    CHAT ||--o{ INVITE_LINK : "invite"
    CHAT ||--o| CHAT : "discussion group"

    MESSAGE ||--o{ MESSAGE_ENTITY : "rich text"
    MESSAGE ||--o{ MEDIA : "attachments"
    MESSAGE ||--o{ REACTION : "reactions"
    MESSAGE ||--o{ READ_RECEIPT : "read by"
    MESSAGE ||--o| MESSAGE : "reply_to"
    MESSAGE ||--o| MESSAGE : "forward_from"

    CALL ||--o{ CALL_PARTICIPANT : "participants"
    REPORT }o--|| MODERATION_ACTION : "resolved by"
```

### Key modelling decisions

| Concern | Decision | Rationale |
| --- | --- | --- |
| Primary keys | UUIDv7-style (time-ordered) `UUID` | Globally unique, no enumeration, but index-local like an integer because the high bits are the timestamp |
| Chats, groups, channels | **One** `chats` table with a `kind` enum (`direct`/`group`/`channel`) | Messages, membership, reactions and read receipts behave identically; a discriminator avoids three near-identical query paths |
| Posts and reels | One `posts` table with `kind` (`image`/`carousel`/`video`/`reel`) | The reel feed is a filtered view over the same graph; likes/comments/saves stay polymorphism-free |
| Likes and saves | Polymorphic `(target_type, target_id)` with a composite unique index | Idempotency comes from the unique constraint, not from application logic |
| Soft deletion | `deleted_at TIMESTAMPTZ NULL` + **partial indexes** `WHERE deleted_at IS NULL` | Keeps hot indexes small while retaining rows for moderation audit |
| Counters | Denormalised columns on the row, corrected by a periodic reconciler | A `SELECT count(*)` on a viral post is the single most reliable way to melt a database |
| Feed | Materialised `feed_entries` for normal accounts, live query for celebrities | See §4 |
| Rich text | `message_entities` rows (offset, length, type) — never HTML in the DB | Telegram's model. Storage stays plain text so search indexing and escaping are trivial |

Full column-level detail lives in `backend/app/models/` and the Alembic migration.

---

## 4. Feed architecture — hybrid fan-out

The classic tension: push-on-write gives fast reads but explodes for accounts with millions
of followers; pull-on-read is cheap to write but slow to read.

AstraSocial splits by author cardinality at a configurable threshold
(`FANOUT_CELEBRITY_THRESHOLD`, default 10 000 followers):

```mermaid
sequenceDiagram
    participant A as Author
    participant API as API
    participant Q as Celery
    participant PG as PostgreSQL
    participant R as Redis

    A->>API: POST /api/v1/posts
    API->>PG: INSERT post (committed)
    API->>Q: enqueue fanout_post(post_id)
    API-->>A: 201 Created
    Q->>PG: SELECT follower_count
    alt follower_count < threshold  (push)
        Q->>PG: INSERT feed_entries (batched, 5k/chunk)
        Q->>R: LPUSH timeline:{follower} + LTRIM 0..999
    else follower_count >= threshold  (pull)
        Q->>R: SADD celebrity:authors {author_id}
        Note over Q,R: no per-follower write
    end
```

At read time `feed_ranker` merges three sources:

1. **Materialised entries** from `feed_entries` (keyset-paginated on `(user_id, score, id)`).
2. **Live celebrity posts** — a single indexed query over the small set of celebrity authors
   the viewer follows.
3. **Injected candidates** — suggested/explore posts, capped at a documented ratio so the
   home feed never becomes an explore feed.

### Ranking

The score is explainable on purpose — every term is logged and returnable via
`?explain=true` so ranking regressions are debuggable rather than mystical.

```
score = w_recency  · exp(-age_hours / HALF_LIFE)
      + w_affinity · affinity(viewer, author)
      + w_engage   · log1p(likes + 2·comments + 3·shares + 0.5·saves)
      + w_type     · media_type_bonus
      - w_seen     · seen_penalty
```

`affinity(viewer, author)` is a Redis-cached rolling aggregate of the viewer's interactions
with that author over 30 days (likes, comments, DMs, profile visits, story views). Weights
live in `config.py` and are hot-reloadable through the feature-flag table, so tuning does not
require a deploy.

---

## 5. Realtime architecture

```mermaid
graph LR
    subgraph "API pod 1"
        C1["Client A socket"]
        M1["ConnectionManager"]
    end
    subgraph "API pod 2"
        C2["Client B socket"]
        M2["ConnectionManager"]
    end
    R[("Redis Pub/Sub")]

    C1 -->|"message.send"| M1
    M1 -->|"PUBLISH chat:{id}"| R
    R -->|"SUBSCRIBE chat:{id}"| M2
    M2 -->|"message.new"| C2
    M1 -->|"echo/ack"| C1
```

* **One socket per client**, multiplexing every chat, presence stream and notification. The
  client subscribes to logical topics over that single connection; there is no
  socket-per-chat fan-out.
* `ConnectionManager` keeps a local `user_id → {sockets}` map for the sockets on *this* pod,
  and a Redis-backed subscription registry so any pod can reach any user.
* **Presence** is a Redis key with a TTL refreshed by heartbeats
  (`presence:{user_id}` → `EX 45`). A missing key means offline; no cleanup job needed,
  and a pod that dies takes its presence with it automatically.
* **Backpressure**: each socket has a bounded outbound queue. On overflow the server drops
  low-priority frames (typing, presence) before high-priority ones (messages), then sends a
  `resync` frame telling the client to refetch from the REST API.
* The protocol is documented in [`API.md`](./API.md#websocket-protocol).

---

## 6. Media pipeline

```mermaid
sequenceDiagram
    participant C as Client
    participant API as API
    participant S3 as MinIO/S3
    participant W as Celery worker

    C->>API: POST /media/upload-intent {mime, size, sha256}
    API->>API: validate mime allowlist + size cap
    API->>S3: generate presigned PUT
    API-->>C: {upload_url, media_id, headers}
    C->>S3: PUT bytes (direct, bypasses API)
    C->>API: POST /media/{id}/complete
    API->>W: enqueue process_media(media_id)
    API-->>C: 202 {state: "processing"}
    W->>S3: GET original
    W->>W: magic-byte sniff · EXIF strip · malware hook
    alt image
        W->>W: WebP/AVIF renditions + blurhash
    else video
        W->>W: FFmpeg HLS 240/480/720/1080 + poster
    end
    W->>S3: PUT renditions
    W->>API: state = ready (DB) + PUBLISH media.ready
```

The API never streams bytes through itself. Uploads go straight to object storage with a
presigned URL, which keeps the request path free of large-body I/O.

---

## 7. Deployment topology

| Service | Replicas | Notes |
| --- | --- | --- |
| `nginx` | 2+ | TLS, HTTP/2, compression, static, WS upgrade |
| `api` | N (stateless) | Gunicorn, `uvicorn.workers.UvicornWorker`, `2·cores+1` |
| `worker` | M | Separate queues: `media` (CPU-heavy), `default`, `fanout` |
| `beat` | 1 | Singleton; periodic cleanup and reconciliation |
| `postgres` | 1 primary + replicas | Read-replica hook in `db/session.py`; 2 endpoints opted in so far (ROADMAP §5.3) |
| `redis` | 1 + replica | Persistence on for the Celery broker DB |
| `minio` | cluster or S3 | Presigned direct upload |
| `meilisearch` | 1 | Rebuildable from PostgreSQL |

See [`DEPLOYMENT.md`](./DEPLOYMENT.md) for concrete commands.

---

## Decisions

Recorded here as required, with the reasoning and the trade-off accepted.

<a id="decisions"></a>

**D1 — Meilisearch over OpenSearch.** The prompt allowed the choice. Meilisearch needs ~50 MB
of RAM against OpenSearch's multi-GB JVM heap, has a one-line Docker service, and typo
tolerance out of the box. *Trade-off:* no aggregations or vector search, so trending-hashtag
computation lives in PostgreSQL + Redis instead of the search engine.

**D2 — Celery over ARQ.** ARQ is smaller and asyncio-native, but Celery has mature beat
scheduling, per-queue routing, and retry semantics that the media pipeline needs. Tasks that
touch the DB open their own short-lived async session via `asyncio.run`.

**D3 — Single `chats` table with a `kind` discriminator.** Direct chats, groups and channels
share message storage, membership, reactions, read receipts and search. Three tables would
triple the query surface for a difference that is really just a permission profile.

**D4 — Time-ordered UUID primary keys.** Sequential integers leak volume and enable
enumeration; random UUIDv4 destroys B-tree locality. A UUIDv7-style key (48-bit millisecond
timestamp + randomness) gives both opacity and insert locality, and doubles as a natural
keyset-pagination cursor.

**D5 — Keyset pagination everywhere, no `OFFSET`.** `OFFSET 100000` makes PostgreSQL walk
100 000 rows. Every list endpoint returns an opaque base64 cursor encoding the sort tuple.
*Trade-off:* no "jump to page 500" — acceptable and correct for infinite-scroll feeds.

**D6 — Denormalised counters with periodic reconciliation.** `like_count` is a column,
incremented in the same transaction as the like. A nightly reconciler repairs drift.
*Trade-off:* a small window of inaccuracy, in exchange for O(1) reads on viral content.

**D7 — Redis for presence instead of the database.** Presence is high-write, low-value,
naturally expiring data. TTL keys mean no cleanup job and automatic recovery from pod death.

**D8 — JWT access tokens plus opaque refresh tokens with reuse detection.** Access tokens are
stateless and short (15 min). Refresh tokens are stored hashed, rotate on every use, and are
chained by family: presenting a consumed refresh token revokes the whole family and alerts
the user. This is the standard mitigation for refresh-token theft.

**D9 — Rich text stored as entity ranges, not markup.** Telegram's approach. The DB holds
plain text plus `(offset, length, type)` rows. Search indexes plain text directly, and there
is no HTML to sanitise, so a whole class of XSS disappears.

**D10 — `legacy_ui` is server-rendered Jinja2 + HTMX.** Gives a zero-build fallback that
works without Node, useful for smoke tests, embedded browsers and debugging the API.

**D11 — Object-level permission checks are a dependency, not a convention.** Every
resource-scoped route resolves through `app/core/permissions.py`, which returns the object
*and* asserts the viewer may act on it. A missing check is then a missing dependency, which
is visible in review, rather than an invisible omission.

**D12 — Blurhash computed in the worker, stored on the media row.** Placeholders must arrive
with the JSON payload, not after a second round trip; the frontend renders the gradient
before any image bytes exist.

**D13 — Pure-Python blurhash implementation vendored in `utils/blurhash.py`.** Avoids a
native build dependency in the worker image for ~80 lines of DCT maths.

**D14 — Python 3.11-compatible syntax while targeting 3.12.** Docker images run 3.12; the
code avoids 3.12-only syntax so it also runs on 3.11 toolchains. No functional cost.
