<div align="center">

# AstraSocial

**A social network that takes Instagram's feed seriously and Telegram's chat seriously, in one codebase.**

Ranked media feed · stories · reels · explore · realtime chat · channels · forums · bots · calls

<sub>FastAPI · PostgreSQL 16 · Redis 7 · Celery · Next.js 15 · React 19 · Tailwind · TypeScript</sub>

</div>

---

## What this is

Most "Instagram clone" projects stop at a list of posts, and most "Telegram clone" projects
stop at echoing text between two browser tabs. The interesting part of either product is the
part that only shows up under load: how a feed stays fast when a celebrity posts to nine
million followers, how a message survives a reconnect without duplicating, how a privacy
setting changed *after* publication is still honoured on the read path.

AstraSocial is an attempt at those parts. It is a working system — 197 passing tests against
real PostgreSQL and Redis, a frontend that compiles and builds, measured latencies rather than
claimed ones — and it is honest about where the working stops. Six features are scaffolds with
the right interface and no substance behind them; they are named individually, with reasons, in
[`docs/ROADMAP.md`](docs/ROADMAP.md). **Secret chats are not end-to-end encrypted**, and that
document says so in its own section rather than in a footnote.

---

## Quickstart

```bash
git clone <this-repo> astrasocial && cd astrasocial
make up
```

One command. Compose builds the images, waits for PostgreSQL and Redis to pass health checks,
runs the migrations, seeds demo data, and starts everything.

| | |
|---|---|
| **App** | http://localhost:3000 |
| **API docs** (Swagger) | http://localhost:8000/docs |
| **Zero-build fallback UI** | http://localhost:8080 |
| **Object storage console** | http://localhost:9001 |

### Sign in

The seed builds a small but genuinely interconnected world — a real follow graph, real
conversations, real gradient images with correct blurhashes — rather than *lorem ipsum* on grey
rectangles. Password is `astra-demo-passphrase` for every account.

| User | Why this one |
|---|---|
| `nadia` | Verified creator with the densest graph. Start here. |
| `omid` | Persian bio and captions — switch the locale to see the RTL layout mirror properly. |
| `astra` | Staff account, so the moderation and admin screens are reachable. |
| `lena` | Creator with a subscription product, for the payments flow. |

No Docker? See [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md#2-local-without-docker) — the whole
stack runs against a local PostgreSQL and Redis, which is how everything here was verified.

---

## Architecture

```mermaid
flowchart TB
    subgraph Clients
        WEB["Next.js 15 · React 19<br/>App Router, RSC"]
        LEG["Zero-build fallback<br/>Jinja2 + HTMX"]
    end

    NGINX["nginx<br/>TLS · rate limits · WS upgrade"]

    subgraph API["FastAPI (stateless, horizontally scaled)"]
        REST["REST · 162 endpoints"]
        WS["WebSocket gateway<br/>bounded queues, priority shedding"]
    end

    subgraph Data
        PG[("PostgreSQL 16<br/>72 tables · 314 indexes")]
        RD[("Redis 7<br/>cache · timelines · presence · pub/sub")]
        S3[("S3 / MinIO<br/>media objects")]
        MS[("Meilisearch<br/>optional; PG full-text is the fallback")]
    end

    subgraph Workers["Celery"]
        MEDIA["media queue<br/>EXIF strip · WebP · HLS ladder"]
        FAN["fanout queue<br/>timeline writes"]
        BEAT["beat · 12 schedules"]
    end

    WEB --> NGINX
    LEG --> NGINX
    NGINX --> REST
    NGINX -.->|upgrade| WS
    REST --> PG
    REST --> RD
    REST --> S3
    REST --> MS
    WS <-->|pub/sub| RD
    REST -->|enqueue| RD
    RD --> MEDIA
    RD --> FAN
    BEAT --> RD
    MEDIA --> S3
    MEDIA --> PG
    FAN --> PG
    FAN --> RD
```

The two decisions that shape everything else:

**Hybrid feed fan-out.** Writing a timeline row per follower is fast to read and impossible for
a celebrity; computing the feed on read is cheap to write and slow for everyone. So the
threshold is a runtime knob: below `FANOUT_CELEBRITY_THRESHOLD` followers a post is pushed into
follower timelines, above it the post is pulled at read time and merged. Measured feed p95 is
**60.6 ms** on 320,000 timeline rows.

**Realtime through Redis Pub/Sub, never process memory.** Two API pods that each keep their own
socket registry cannot deliver a message from one to the other. Every server-bound frame is
published to Redis and every pod's bridge fans it out to the sockets it holds — which is what
makes the API genuinely stateless, and is verified across two processes.

Full write-up, ER diagram, request lifecycles and 14 numbered decisions with their trade-offs:
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Screens

<!--
  Screenshots are not committed. The legacy UI at :8080 was captured during verification, but
  publishing images of a seeded database in a README that may be read out of context is a
  worse trade than leaving this list precise. Reproduce any of them in one command:
      make up   →   http://localhost:3000   →   sign in as nadia
-->

| Route | What to look at |
|---|---|
| `/` | Large-title collapse on scroll, story tray, optimistic likes, blurhash-first images |
| `/reels` | Full-height snap scroll; only the ≥ 60 % visible reel decodes |
| `/chats/[id]` | Bubble tails and run grouping, delivery ticks, typing indicator, optimistic send |
| `/explore` | Trending hashtags by velocity, not volume; gradient tiles before any image loads |
| `/stories/user/[id]` | Hold to pause — a 220 ms threshold separates a hold from a tap |
| `/[username]` | Sticky segmented control, grid ↔ reels ↔ tagged |
| `/settings/notifications` | 22 notification kinds × 3 channels, grouped into the five categories people actually think in |

The design system — springs by damping and response rather than duration, velocity handed off
from gesture to animation, momentum projection for sheet detents, rubber-banding at bounds,
size-specific letter tracking — is documented in [`docs/DESIGN.md`](docs/DESIGN.md). Every
interruptible animation is interruptible; nothing waits for a previous animation to finish
before responding to a touch.

---

## Verified, not asserted

Everything in this table was measured or executed in this repository. Where something could not
be measured, it is listed as unmeasured rather than estimated.

| | Result |
|---|---|
| Backend tests | **197 passing** against real PostgreSQL 16 + Redis 7 |
| WebSocket protocol | **12/12** checks, including cross-process delivery and topic authorisation |
| Feed latency p50 / p95 | **55.1 ms / 60.6 ms** on 2,020 users · 40k posts · 320k timeline rows |
| Feed query plan | `Index Only Scan Backward`, 26 buffers, **0.565 ms** |
| Keyset vs `OFFSET` | 99 buffers flat vs 55 → 477 growing with depth |
| N+1 | **0** — max repeats of any identical statement on a hot endpoint is 1 |
| WCAG 2.2 AA contrast | **30/30** palette pairs, both themes |
| Frontend build | `next build` succeeds · 33 routes · **102 kB** shared First Load JS |
| Types & lint | `mypy app`, `ruff`, `black`, `tsc`, `eslint` — all clean, all gated in CI |
| Tailwind classes that resolve to real CSS | **38/38** — see below |
| Dependency advisories | **0** (`npm audit`; `pip-audit` and Trivy in CI); Dependabot batches the upgrades |
| Lighthouse | **not measured** — no Chrome available. See ROADMAP §3.1. |
| k6 load test | **not run** — script complete, k6 unavailable. See ROADMAP §3.2. |

The verification pass was not ceremonial. It found a two-factor login handler calling a helper
that lived in another module (every 2FA account would have got an HTTP 500), a frontend
interface that had drifted from its backend schema, and a WebSocket send path that never
notified bots — meaning bots in a chat received nothing while the connection was healthy. All
three are fixed, each has a regression test, and each test was confirmed to fail when the fix
is reverted. [`docs/ROADMAP.md`](docs/ROADMAP.md#1-verified-state-at-a-glance) has the detail.

One of those checks is unusual enough to explain. `scripts/check_tailwind_classes.mjs` reads
the **compiled** CSS and asserts that every theme-derived utility class used in the source
actually produces a rule. It exists because a design token declared in `tokens.css` but never
mapped in `tailwind.config.ts` gives you a class that is valid TypeScript, passes ESLint, and
builds successfully — while emitting no CSS whatsoever. The element just renders with no
background and nothing anywhere reports a problem. The check found two live instances the first
time it ran.

---

## Working on it

```bash
make install          # venv + npm install
make services         # Postgres, Redis, MinIO, Meilisearch only
make dev              # API with reload      → :8000
make dev-frontend     # Next.js dev server   → :3000
make dev-legacy       # zero-build UI        → :8080

make check            # lint + typecheck + test, exactly what CI runs
make query-count      # prove the hot endpoints are N+1-free
make contrast         # every palette pair against WCAG 2.2 AA
make check-classes    # catch Tailwind classes that generate no CSS
make reset-db         # drop, migrate, seed
```

`make help` lists the rest.

---

## Layout

```
backend/          FastAPI app — 102 modules, 35k lines
  app/
    api/v1/       162 endpoints across 7 routers
    core/         security, rate limiting, pagination, permissions, middleware
    db/           models, 3 migrations (72 tables, 314 indexes), seed
    models/       15 modules
    services/     26 modules — the business logic lives here, not in handlers
    ws/           protocol, connection manager, Redis bridge, frame router
    workers/      Celery app + 28 tasks, 12 beat schedules
  tests/          197 tests against real PostgreSQL and Redis
frontend/         Next.js 15 · React 19 · 54 files, 9.2k lines, 32 routes
legacy_ui/        Zero-build Jinja2 + HTMX fallback, no npm required
docs/             ARCHITECTURE · API · DESIGN · PERFORMANCE · SECURITY · DEPLOYMENT · ROADMAP
nginx/            TLS, rate zones, WS timeouts, immutable asset caching
scripts/          load test, contrast check, backup, migrate
```

### Why there are two frontends

The Next.js app is the real one. `legacy_ui/` is a server-rendered Jinja2 + HTMX UI that needs
no npm, no build step and no JavaScript bundle — it exists so the API is demonstrably usable
from a plain browser, and so a reviewer with a broken Node install can still see the product
work. It covers the feed, chats, a chat room with polling, and profiles. It is also the reason
the accessibility check has teeth: **0 images without alt text**, verified on rendered HTML.

---

## Documentation

| | |
|---|---|
| [`ARCHITECTURE.md`](docs/ARCHITECTURE.md) | System and ER diagrams, request lifecycles, ranking formula, 14 numbered decisions |
| [`API.md`](docs/API.md) | Every endpoint with auth requirements, cursor pagination, full WebSocket protocol |
| [`DESIGN.md`](docs/DESIGN.md) | Tokens, materials, typography, motion — the spring table and why duration is the wrong unit |
| [`PERFORMANCE.md`](docs/PERFORMANCE.md) | Measured latencies, query plans, index strategy, bundle sizes |
| [`SECURITY.md`](docs/SECURITY.md) | 13 sections, including §12: what is *not* done |
| [`DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Local, non-Docker local, production topology, TLS, backups, troubleshooting |
| [`ROADMAP.md`](docs/ROADMAP.md) | **Read this second.** Scaffolds, gaps, unmeasured claims, ordered next steps |

---

<div align="center">
<sub>Built as a single deliverable. If something here is wrong, ROADMAP.md is where I said so first.</sub>
</div>
