# [ASTRA-1] AstraSocial — Instagram-style feed + Telegram-style realtime chat

> **Note on the task ID prefix.** The tracking page for this work is in a Notion database that
> has no ID property, so there is no real database prefix to use. `ASTRA-1` is a stand-in — if
> the tracker gains an ID property, retitle this PR with the real one.

> **Open this as a draft.** It could not be opened from the build environment: the credentials
> there had read-only access to this repository, so `git push` returned 403 and the GitHub API
> refused to create the ref. See `GIT_BUNDLE_README.md` in the archive for the two commands that
> get the branch pushed from a machine that does have write access.

## What this is

A social network that takes Instagram's feed seriously and Telegram's chat seriously, in one
codebase: ranked media feed, stories, reels, explore, profiles — plus realtime chat, channels,
forums, bots and call signalling.

- **Backend:** FastAPI on PostgreSQL 16 + Redis 7 + Celery. 162 endpoints, 72 tables, 314
  indexes, 3 migrations, 100 modules / 34k lines.
- **Frontend:** Next.js 15 / React 19 / Tailwind. 24 routes, 44 files / 7.6k lines.
- **Also:** a zero-build Jinja2 + HTMX fallback UI, a Compose stack, nginx edge config, CI with
  six jobs, and seven documents.

## The two decisions that shape everything else

**Hybrid feed fan-out.** Writing a timeline row per follower is fast to read and impossible for
a celebrity; computing the feed on read is cheap to write and slow for everyone. So the
crossover is a runtime knob: below `FANOUT_CELEBRITY_THRESHOLD` followers a post is pushed into
follower timelines, above it the post is pulled at read time and merged into the ranked page.

**Realtime through Redis Pub/Sub, never process memory.** Two API pods that each keep their own
socket registry cannot deliver a message from one to the other. Every server-bound frame is
published to Redis; each pod's bridge fans it out to the sockets it holds. That is what makes
the API genuinely stateless, and it is verified across two processes rather than asserted.

Fourteen numbered decisions with their trade-offs are in `docs/ARCHITECTURE.md#decisions`.

## Verification

Everything below was measured or executed, not estimated.

| | Result |
|---|---|
| Backend tests | **197 passing** against real PostgreSQL 16 + Redis 7 |
| WebSocket protocol | **12/12**, including cross-process delivery and topic authorisation |
| Feed latency p50 / p95 | **55.1 / 60.6 ms** on 2,020 users · 40k posts · 320k timeline rows |
| Feed query plan | `Index Only Scan Backward`, 26 buffers, **0.565 ms** |
| Keyset vs `OFFSET` | 99 buffers flat vs 55 → 477 growing with depth |
| N+1 | **0** — max repeats of any identical statement on a hot endpoint is 1 |
| WCAG 2.2 AA contrast | **30/30** palette pairs, both themes |
| Frontend build | `next build` succeeds · 33 routes · **102 kB** shared First Load JS |
| Types & lint | `mypy app`, `ruff`, `black`, `tsc`, `eslint` — all clean, all gated in CI |
| Dependency advisories | **0** (`npm audit`; `pip-audit` and Trivy in CI); Dependabot batches upgrades |
| Tailwind classes that resolve to real CSS | **38/38** (`scripts/check_tailwind_classes.mjs`) |
| Lighthouse | **not measured** — no Chrome available |
| k6 load test | **not run** — script complete, k6 unavailable |

## Three real bugs the verification pass found

Each is fixed, each has a regression test, and each test was confirmed to fail when the fix is
reverted.

1. **Every 2FA account would have got an HTTP 500 on sign-in.** `POST /auth/login` called
   `auth_service.create_mfa_challenge_token(...)`, but that helper lives in `app.core.security`
   and the service module never re-exported it. The service-layer unit tests all passed —
   they never went through HTTP. Found by mypy, which is now a hard CI gate rather than an
   advisory warning, because it earned it.

2. **Voice-note bubbles read a property that did not exist.** The frontend `MediaOut` interface
   had drifted from `app/schemas/common.py` and was missing `waveform`. Found by compiling the
   frontend for the first time, which also caught a `useRef<T>()` call React 19's types reject
   and an unguarded `entries[0]` in the reels intersection observer.

3. **Bots in a chat received nothing while the connection was healthy.**
   `notify_bots_in_chat` was called from exactly one place: the REST endpoint. The WebSocket
   `message.send` handler — the primary send path, REST being the fallback for a degraded
   connection — never called it. Found by writing the bot tests that did not exist.

There is a pattern in all three: every one lived in a seam between two things that each looked
correct on their own. None would have been found by reading either side in isolation.

The second commit — which builds the eight settings screens and adds Dependabot — found three
more of the same shape, and added a check for one whole class of them.
`scripts/check_tailwind_classes.mjs` reads the **compiled** CSS and asserts that every
theme-derived utility class in the source actually produces a rule, because a token declared
in `tokens.css` but never mapped in `tailwind.config.ts` gives you a class that type-checks,
lints and builds cleanly while emitting no CSS at all. It found two live instances immediately.
Details are in the commit message and in `docs/ROADMAP.md` §4.

## What is *not* done

`docs/ROADMAP.md` is the honest gap list and is worth reading before the code. The headline:

- **Secret chats are not end-to-end encrypted.** Key *storage* exists; there is no key
  agreement, no ratchet, no client-side encryption. Message bodies in a "secret" chat sit in
  PostgreSQL in plaintext like any other message. Documented in the schema, in `SECURITY.md`
  §12, and in `ROADMAP.md` §2.1.
- NSFW classification returns `0.0`. Malware scanning is a gated no-op.
- WebRTC has signalling but no TURN and no SFU, so peers behind symmetric NAT will fail.
- Web Push and Stripe are wired end to end but inert without credentials.
- Group/channel management, the call screen, the story composer, saved collections,
  onboarding and a bot developer console have working endpoints but no UI. (The eight
  settings sub-pages **are** now built — see the second commit.)
- Read-replica routing covers **2 of 57** `GET` endpoints, because most of the rest perform an
  incidental write. An earlier draft of `DEPLOYMENT.md` claimed it worked automatically; it did
  not, and now the document says what is true.

## Reviewing this

```bash
make up            # everything, migrations and seed included → :3000
make check         # lint + typecheck + test, exactly what CI runs
make query-count   # prove the hot endpoints are N+1-free
make contrast      # every palette pair against WCAG 2.2 AA
```

Sign in as `nadia` (richest graph), `omid` (Persian, RTL), `astra` (staff), or `lena`
(subscription product). Password `astra-demo-passphrase`.

## Explainer

A long-form walkthrough — background, intuition with toy data, a code tour, the manual QA
script, two rejected alternatives with pros and cons, and a five-question quiz:

**[AstraSocial — explainer: how a feed and a chat system share one codebase](https://app.notion.com/p/3aae85897de28112835ae137689d0cd7)**

Tracking page: [Build AstraSocial](https://app.notion.com/p/3aae85897de281e28044d4659b93f770)
