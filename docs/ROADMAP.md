# Roadmap — what is real, what is a scaffold, what is missing

This document exists because the rest of the documentation describes what the system *does*,
and a reader deserves an equally specific account of what it *doesn't*. Every item below was
checked against the code before being written down. Nothing here is aspirational padding, and
nothing that is genuinely finished is listed as a gap in order to look humble.

The organising distinction is between three states:

> **Built** — implemented, exercised by a test or a manual verification run, and the numbers
> quoted for it were measured rather than estimated.
>
> **Scaffold** — the interface, the schema and the call sites exist and are correct, but the
> substance behind them does not. A scaffold is honest only if it is labelled; an unlabelled
> scaffold is a lie with good intentions.
>
> **Missing** — not started. Sometimes because it needs infrastructure that isn't here,
> sometimes because it needs a decision nobody has made, sometimes because it is simply the
> next thing.

---

## 1. Verified state at a glance

| | Count | How it was checked |
|---|---|---|
| Backend Python files / lines | 102 / 35,082 | `find` + `wc` |
| Frontend TS/TSX files / lines | 54 / 9,228 | `find` + `wc` |
| HTTP endpoints | 162 route decorators | `grep` over `app/api` |
| Database tables / indexes | 72 / 314 | `information_schema` on a migrated database |
| Alembic migrations | 3, applied cleanly from empty | `alembic upgrade head` |
| Backend tests | **197 passing** | `pytest` against real PostgreSQL 16 + Redis 7 |
| WebSocket protocol checks | **12/12 passing** | out-of-band script, two processes |
| WCAG 2.2 AA contrast pairs | **30/30 passing** | `scripts/contrast_check.mjs`, both themes |
| Frontend typecheck | **clean** | `tsc --noEmit` |
| Frontend lint | **clean** | `next lint --max-warnings 0` |
| Tailwind classes resolve to CSS | **38/38** | `scripts/check_tailwind_classes.mjs` |
| Settings endpoint tests | **21 passing** | `tests/test_settings_api.py`, plus 19/19 checked against a live server |
| Frontend production build | **succeeds** | `next build`, 33 routes |
| Backend lint / format / types | **clean** | `ruff`, `black --check`, `mypy app` |
| Dependency advisories | **0** | `npm audit`; `pip-audit` in CI |

Two of those numbers are worth a sentence each, because they were not free.

`mypy app` reaching zero found a real defect: the `POST /auth/login` handler called
`auth_service.create_mfa_challenge_token(...)`, but that function lives in `app.core.security`
and the service module never re-exported it. Every account with an authenticator app attached
would have received an HTTP 500 instead of a two-factor challenge. The service-layer unit
tests all passed, because they never went through HTTP. There are now two tests that do
(`tests/test_auth.py::test_login_with_totp_returns_a_challenge_then_completes` and
`::test_mfa_challenge_token_is_not_an_access_token`), and both fail with `AttributeError` if
the fix is reverted — which was confirmed, not assumed. Because mypy earned its status this
way, CI treats it as a hard gate rather than an advisory warning.

Compiling the frontend for the first time found a second one: the `MediaOut` interface in
`PostCard.tsx` had drifted from `app/schemas/common.py` and was missing `waveform`, which the
voice-note bubble reads. It also caught a `useRef<T>()` call that React 19's types reject and
an unguarded `entries[0]` in the reels intersection observer.

Writing §4's line about the bot platform having no tests, and then writing them, found a third
and worse one. `notify_bots_in_chat` was called from exactly one place: the REST endpoint
`POST /chats/{id}/messages`. The WebSocket `message.send` handler — which is how the app
actually sends a message, the REST route being the fallback for a degraded connection — never
called it. **A bot sitting in a chat received nothing at all while the socket was healthy**,
which is to say almost always. It is fixed, and
`tests/test_bots.py::test_websocket_send_notifies_bots` drives the frame handler directly and
fails with `assert 0 == 1` if the fix is removed — again, checked rather than assumed.

There is a pattern in all three. Every one of them lived in a seam: between two modules that
each looked correct, between a schema and its hand-written mirror, between two entry points to
the same operation where only one was wired up. None of them would have been found by reading
either side in isolation, and none of them were found by the tests that existed. That is worth
keeping in mind when reading the rest of this document, because the gaps listed below are the
ones I know about.

---

## 2. Scaffolds

Each of these has the right shape and the wrong insides. They are ordered by how likely a
reader is to mistake them for finished work.

### 2.1 Secret chats are **not** end-to-end encrypted

This is the most important item in the document, so it goes first.

`Chat.e2e_enabled`, the self-destruct timer, and per-device public-key storage all exist and
work. What does not exist is any key agreement, any ratchet, any sealed sender, and any
client-side encryption of message bodies. **Message text in a "secret" chat is stored in
PostgreSQL in plaintext, exactly like every other message.** The schema comment in
`app/models/chat.py` says so; this document says so; `SECURITY.md` §12 says so.

The reason it is a scaffold rather than absent is that retrofitting E2E onto a message store
that assumed server-side plaintext is a schema migration and a client rewrite, whereas
building the key-storage tables up front costs almost nothing. The reason it is dangerous is
that a user who sees "secret chat" in a UI will reasonably assume Signal-grade guarantees.

**To finish it:** implement X3DH for key agreement and Double Ratchet for message keys;
move body encryption into the client so the server only ever sees ciphertext; add a
device-verification UI (safety numbers); decide what happens to search, moderation, push
notification previews and multi-device history — all of which currently depend on the server
being able to read the message. That last clause is the actual work. The cryptography is a
library call; the product consequences are not.

### 2.2 NSFW classification returns `0.0`

`moderation.nsfw_score_stub()` has the correct signature, is called from the right place in
the media pipeline, and returns a hard-coded `0.0` for everything. It classifies nothing.

Returning a plausible-looking fabricated confidence would be worse than returning none,
because a downstream reviewer would treat it as signal. The auto-hide threshold is wired and
tested against synthetic scores, so a real model drops into one function.

**To finish it:** run an image classifier (a NSFW-detection model behind an inference service,
or a cloud vision API) in the media worker, feed the score into the existing threshold logic,
and add a human review queue for the band between "obviously fine" and "obviously not".

### 2.3 Malware scanning is a gated no-op

`MALWARE_SCAN_ENABLED` gates a hook with no scanner behind it. Uploads *are* checked by magic
bytes against the declared MIME type — that part is real and tested, and it stops the
"rename `payload.exe` to `photo.jpg`" class of attack — but nothing inspects file contents for
known-malicious payloads.

**To finish it:** run ClamAV as a sidecar (or call a cloud scanning API) from the media worker
before the object is marked `ready`, and decide the failure policy: quarantine, delete, or
flag for review.

### 2.4 WebRTC has no TURN server and no SFU

Signalling is complete and tested end to end: offer, answer, ICE candidate relay, and call
teardown all traverse the WebSocket layer with proper authorisation. What is missing is media
infrastructure.

Without TURN, **two peers behind symmetric NAT will fail to connect**, which in practice means
a meaningful fraction of mobile-to-mobile calls. Without an SFU, group calls are a full mesh:
*n*−1 upstreams per participant, which stops being viable somewhere around four people.

**To finish it:** deploy coturn with credentials issued per call (short-lived HMAC), and add an
SFU (mediasoup, Janus, or LiveKit) for group calls, with the signalling layer choosing mesh
below a threshold and SFU above it.

### 2.5 Web Push records attempts instead of delivering

VAPID key configuration, subscription storage, endpoint expiry handling and the service-worker
`push` listener are all implemented. Actual delivery needs `pywebpush` and configured VAPID
keys. Without them the task logs the attempt and returns `0` rather than reporting a delivery
that did not happen.

**To finish it:** add `pywebpush`, generate a VAPID key pair, set `VAPID_PUBLIC_KEY` /
`VAPID_PRIVATE_KEY` / `VAPID_SUBJECT`, and handle `410 Gone` by pruning the subscription (the
pruning path is already written).

### 2.6 Stripe runs in a deterministic local mode

Checkout session creation, signature-verified webhooks, idempotent event handling keyed on the
Stripe event ID, and the payout ledger are all wired end to end and tested. With no API key
configured, the service returns deterministic fake session IDs so the flow can be exercised
locally. **No card is charged without real credentials**, and the production config guard
refuses to boot with a placeholder key.

**To finish it:** set live keys, register the webhook endpoint, and complete Connect onboarding
for payouts. Then the genuinely hard part, which is not code: tax handling, chargeback policy,
and the regulatory question of whether you are a payment facilitator.

### 2.7 Live streaming is a feature flag over an empty room

The `live_streaming` flag exists and is off. There is no ingest, no transcoding ladder for
live, no playback. The `Story` model has a comment about origin-serving that describes intent
rather than implementation.

**To finish it:** RTMP or WHIP ingest, a live HLS packager, and a viewer-count fan-out path.
This is a project, not a task.

---

## 3. Unmeasured performance claims

Everything in `PERFORMANCE.md` is measured **except** the two items below, which are called
out there as well. They are listed here so a reader who only opens this file still learns
about them.

### 3.1 Lighthouse has never been run

There is no Chrome in the build environment, so no Lighthouse score exists. The structural
work that determines the score is in place and verifiable by inspection — reserved aspect
ratios on every image, route-level code splitting (measured: 102 kB shared, ≤ 6 kB per route),
an immutable-asset cache policy, semantic landmarks, focus management, and a 30-pair contrast
check that passes — but **the number itself is unknown**, and a number is what Lighthouse is
for.

**To finish it:** `npm run build && npm start`, then `lighthouse http://localhost:3000 --preset
desktop` and again with mobile throttling. Expect the first run to find things; that is the
point of running it.

### 3.2 k6 load test has never been run

`scripts/loadtest.js` models the real traffic mix (~60 % feed reads, 20 % chat list, 10 %
likes, 5 % search, 5 % sends) plus a parallel WebSocket scenario, with the latency targets
expressed as pass/fail thresholds so a regression breaks the run. k6 is not installed here, so
there are no concurrency numbers.

The latencies quoted in `PERFORMANCE.md` §1 are **single-request** measurements against a
seeded database of 2,020 users / 40,000 posts / 320,000 feed entries / 40,000 messages. They
are real, and they are not the same thing as p95 under load. Connection-pool saturation,
lock contention on hot counter rows, and Redis round-trip amplification are exactly the
failures that only appear under concurrency.

**To finish it:** install k6, run `make loadtest` against a seeded stack, and expect to
discover that at least one of the counter-increment paths needs the buffered-write treatment
that likes already have.

---

## 4. Screens that are not built

The backend endpoints for all of these exist, are documented in `API.md`, and work — you can
drive every one of them from the Swagger UI today. What is missing is the interface.

`frontend/src/app/settings/[section]/page.tsx` still exists as a catch-all rendering an honest
`NotBuilt` component, but its section map is now empty: a visible, specific gap is more useful
than a plausible-looking dead end, and the honest thing to report is that there is currently no
gap left for it to describe.

### Built since the first pass

**All eight settings sub-pages are now real routes.** Edit profile (with avatar upload through
the presigned-URL flow, and up to five profile links), two-factor setup (including the
show-once recovery codes), signed-in devices, blocked accounts, muted accounts, close friends,
notification preferences, and data export. Each was verified against the running API rather
than only compiled: **19 of 19 endpoint checks pass**, covering every call the eight screens
make, including the round trip of enabling and disabling TOTP and of replacing the
close-friends list.

Two defects turned up in the new code, both of a kind worth noting because neither the
type-checker nor the linter nor the build could see them:

* The close-friends screen fetched `/users/{username}/following`, which does not exist — the
  route is `/follows/{user_id}/following`, keyed by ID. It 404'd. Only calling it against a
  real server found that.
* A warning banner used `bg-orange-quiet`. `--orange-quiet` is a real custom property in
  `tokens.css`, so the class was valid TypeScript, passed ESLint and built successfully — but
  it was never mapped in `tailwind.config.ts`, so Tailwind emitted no rule and the banner had
  no background. There is now a check for this whole class of bug
  (`scripts/check_tailwind_classes.mjs`, wired into CI after the build), and the first thing
  it found was a second instance: a `focus:shadow-focus` in the same batch of new code that
  also resolved to nothing.

The same pass also fixed a pre-existing bug the new screens made obvious: the privacy toggles
on `/settings` were hard-coded to guessed values (`checked={false}`, `checked={true}`) because
the frontend's `CurrentUser` interface omitted the privacy fields entirely. It now mirrors
`UserPrivate`, and the toggles reflect the account.

**Not routed at all:**

* **Group / channel info and member management.** `GET /chats/{id}`, member list, promote,
  demote, kick, permissions, and invite links are all implemented server-side.
* **Call screen.** Signalling works and is tested; there is no UI to place or answer a call.
  Given §2.4, a call UI without TURN would mostly demonstrate connection failures.
* **Story composer.** Stories can be created via the API and are seeded; the viewer is built
  (progress rings, hold-to-pause, reply-to-story) but there is no creation interface.
* **Saved collections.** Save/unsave works; the collection browser does not exist.
* **Onboarding.** New accounts land on an empty feed. `GET /users/suggested` exists with
  explainable reasons, so the interest-picking flow has data to work with.
* **Bot management.** No developer console. The platform underneath it — tokens, rotation,
  the long-poll update queue, webhooks, command registration and the group privacy rule — is
  implemented and now has 19 tests (`tests/test_bots.py`). It had none until writing this
  section revealed the fact, and writing those tests immediately found a functional bug: see
  §1.

---

## 5. Deferred engineering

These are decisions to postpone something, not oversights. Each includes why.

### 5.1 PostgreSQL table partitioning

`messages` and `feed_entries` are the two tables that grow without bound. Neither is
partitioned.

The right partition keys are obvious — `messages` by `chat_id` hash or `created_at` range,
`feed_entries` by `user_id` hash — and the indexes are already designed so that partitioning
would not change any query. It is not done because partitioning a table that has never been
under load optimises a bottleneck nobody has observed, and it makes every subsequent migration
more awkward. The measured `Index Only Scan Backward using ix_feed_entries_user_score` at
26 buffers and 0.565 ms on 320,000 rows says the current design has room.

**Trigger to revisit:** when `feed_entries` passes a few hundred million rows, or when vacuum
on `messages` starts showing up in monitoring.

### 5.2 Signed-URL caching

Every media URL in a response is a freshly signed S3 URL. Signing is HMAC — cheap — but a feed
page with 20 posts signs 20–100 URLs, and that is measurable work repeated on every request
for the same objects.

The fix is to cache signed URLs in Redis keyed by object key with a TTL slightly shorter than
the signature's own expiry. It is not done because the measured feed p95 is 60.6 ms and
signing is not the dominant term; doing it now would add a cache-invalidation surface for no
observed benefit.

### 5.3 Read-replica routing covers two endpoints out of fifty-seven

`app/db/session.py` exposes `get_read_session`, which falls back to the primary when
`DATABASE_REPLICA_URL` is unset, and `app/deps.py` wraps it as `ReadSessionDep`. **Exactly two
of the 57 `GET` endpoints use it**: `GET /explore/trending` and `GET /explore/topics/{slug}`.
Both were read line by line first and are pure `SELECT` plus a Redis cache write.

The reason the other 55 are not opted in is that most of them write. Viewing a story registers
the view. Reading a chat advances the last-read marker and clears the unread count. Loading the
feed records which posts were seen so the ranker can dampen them. Opening a profile records an
affinity signal. Every one of those would raise `cannot execute INSERT in a read-only
transaction` against a real replica, so a blanket swap would convert a working system into a
broken one.

Writing this section is what caught the problem: an earlier draft of `DEPLOYMENT.md` claimed
that "read-only endpoints route there automatically", which was simply false — `ReadSessionDep`
was declared and never used anywhere. It is now used, and the deployment guide says what is
actually true.

**To finish it:** audit the remaining `GET` handlers one at a time, separating the genuinely
read-only ones from those with side effects, and for the latter decide whether the side effect
belongs in a background task instead (most of them do — recording a view does not need to be
on the request's critical path). Then add replica-lag awareness, because a user who writes and
immediately reads can otherwise observe their own write missing: either pin that session to the
primary for a few seconds, or expose the write LSN and have reads wait for it.

### 5.4 The Celery beat schedule has never run for a week

Twelve periodic tasks are defined and each has been invoked directly in testing. What has not
happened is a week of them running on schedule, which is when you find out that the story
expiry job and the counter roll-up job contend, or that a task's runtime exceeds its interval.

---

## 6. Security gaps

Reproduced from `SECURITY.md` §12 so this document stands alone. Every item there is genuine.

1. **Apple's JWKS is fetched with default caching.** The `id_token` signature *is* verified,
   but the key set is not pinned or aggressively cached, so a JWKS outage breaks Apple sign-in.
2. **No penetration test.** The tests here assert properties the authors thought to check.
   That is a different thing from an adversary looking for the ones they didn't.
3. **No secrets manager.** Secrets come from the environment. Production should front that with
   Vault, AWS Secrets Manager or equivalent.
4. **No WAF or DDoS protection.** Nginx rate limiting sheds a flood; it does not stop a
   distributed one.
5. **No mTLS between services.** Compose puts them on a trusted network.
6. **No automated dependency updates.** CI scans with Trivy and `pip-audit` and fails on
   HIGH/CRITICAL, and `npm audit` is currently at zero — but nothing opens the upgrade PR.
   Dependabot or Renovate is a one-file change.
7. **Log retention and access control are undefined.** Structured logs go to stdout with
   redaction applied; where they land, who can read them, and how long they live are
   deployment decisions that have not been made.

One dependency note, since it is fresh: the frontend was on Next 15.1.6, which carries a
critical advisory. It is now on 15.5.22 with `overrides` pinning patched `postcss`, `sharp`,
`brace-expansion` and `minimatch`, and `npm audit` reports **0 vulnerabilities**. The eslint
dependency chain needed those overrides because the alternative fix was a major-version jump
to eslint 10 and a flat-config migration.

---

## 7. Ordered next steps

If someone picks this up tomorrow, this is the order I would go in, and why.

1. **Run Lighthouse and k6.** Both are one command against an existing script. They are first
   because they are the only items that convert unknowns into facts, and facts reorder
   everything after them.
2. ~~**Enable Dependabot or Renovate.**~~ **Done** — `.github/dependabot.yml` covers pip, npm,
   the three Dockerfiles and the workflow actions. Patch and minor bumps are batched weekly per
   ecosystem because one PR per package on ~370 npm packages is a firehose nobody reviews, and
   an unreviewed dependency PR is worse than none. Majors arrive individually; `next` and
   `eslint` majors are excluded, since both are deliberate human-driven migrations.
3. ~~**Build the settings sub-pages.**~~ **Done** — see §4.
4. **Wire Web Push properly.** One dependency, one key pair, and the notification system stops
   being half a system. The interface is now built and waiting for it: the preferences screen
   reads `GET /notifications/push/vapid-key` and, when the deployment has no keys, disables the
   push column and says so rather than offering a switch that cannot work.
5. **Deploy TURN.** Unblocks calls for real users on real networks. The SFU can wait; TURN
   cannot.
6. **Land a real NSFW classifier and malware scanning.** These are the two scaffolds where the
   gap between the interface and the substance has actual safety consequences.
7. **Decide about secret chats.** Either implement E2E properly — accepting what it costs in
   search, moderation, push previews and multi-device history — or rename the feature so it
   stops implying a guarantee it does not provide. Shipping the current state under the word
   "secret" is not one of the options.
8. **Group and channel management UI.** The largest remaining coherent feature with a complete
   backend behind it.
9. **Revisit partitioning and signed-URL caching** — but only after step 1 produces numbers
   that say they matter.
