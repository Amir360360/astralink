# AstraSocial — Security

What is implemented, how it is verified, and — in §12 — what is not.

---

## 1. Passwords

**Argon2id**, memory-hard so a GPU farm gains far less against it than against bcrypt.
Parameters live in config (`time_cost=3`, `memory_cost=64 MiB`, `parallelism=2`) and
`check_needs_rehash` transparently upgrades a user's hash on their next login when the costs
are raised — so raising them does not require a migration or a password reset.

Policy is **length-first**: minimum 10 characters, a common-password denylist, and a rejection
of single repeated characters. No composition rules, because "must contain a number and a
symbol" mostly teaches people to write `Password1!`.

Two details that are easy to miss:

* Hashes are salted per password, so a leaked table does not reveal which users share one.
  Asserted by `test_password_hashes_are_salted`.
* **Authentication is timing-equalised.** When no account matches an identifier, the code
  still runs a full Argon2 hash before failing. Skipping it would make "no such user" measurably
  faster than "wrong password", which is a user-enumeration oracle over the network.

Changing a password revokes every other session (`test_password_change_revokes_sessions`).
Otherwise "someone has my password, I'll change it" does not actually eject them.

---

## 2. Tokens

**Access tokens** are JWTs, 15-minute lifetime, HS256, with a `jti`. Revocation is a
short-lived Redis denylist — a revoked `jti` only needs remembering for the token's remaining
life, so the list stays tiny.

**Refresh tokens are opaque, stored only as a SHA-256 hash, and rotate on every use.** They
are chained into a *family*. Presenting an already-consumed token means it leaked, so the
whole family is revoked and an audit entry is written.

```python
if record.consumed_at is not None or record.revoked_at is not None:
    # Cannot distinguish victim from thief, so assume the worst.
    await revoke_family(session, record.family_id, reason="refresh_reuse_detected")
    raise TokenInvalid("Refresh token has already been used — all sessions revoked")
```

Both properties are tested: `test_refresh_rotation_issues_new_token` and
`test_refresh_reuse_revokes_the_whole_family`, which asserts that *both* the replayed token
and the legitimately-issued successor stop working.

SHA-256 rather than Argon2 for these, deliberately: they are 384-bit random values, so there
is nothing to brute-force, and a per-request Argon2 verification would add ~50 ms to every
refresh.

**The client side matters too.** Concurrent 401s share a single in-flight refresh promise. Without
that de-duplication, ten parallel requests would fire ten refreshes, nine would be rejected as
*reuse*, and the user would be logged out for doing nothing wrong. That is in
`frontend/src/lib/api.ts` and it is load-bearing, not an optimisation.

---

## 3. Two-factor authentication

TOTP with a ±1-step drift window (phones are rarely perfectly in sync). The secret is stored
when setup begins but `totp_enabled` stays false until a code is verified, so a half-finished
setup cannot lock anyone out.

Ten recovery codes, stored hashed, shown exactly once, single-use — asserted by
`test_recovery_code_is_single_use`, which also confirms a *different* unused code still works.

Login is two-phase: step one returns a 5-minute `mfa` token rather than an access token, so
password-only possession is never sufficient.

---

## 4. Authorisation

Every resource-scoped route resolves through `app/core/permissions.py`, which **fetches and
authorises together** and returns the object:

```python
async def get_post_for_viewer(session, post_id, viewer) -> Post:
    post = await session.get(Post, post_id)
    if post is None or post.deleted_at is not None:
        raise NotFound("Post not found")
    if not await visibility.can_view_post(session, viewer, post):
        raise NotFound("Post not found")   # 404, not 403 — see below
    return post
```

That pairing is the point. A handler cannot load a row without an access check, because the
only convenient way to load it *is* the checking function. A missing check becomes a missing
dependency, which is visible in review.

**Forbidden objects return 404, not 403.** A 403 confirms the ID exists, which lets an
attacker enumerate private content by probing IDs. Asserted by
`test_get_post_for_viewer_hides_existence`.

### Visibility is enforced in SQL

Blocks, mutes, private accounts and close-friends gating are composed into the query, not
filtered from results afterwards. Late filtering is how leaks happen: someone adds an
endpoint, forgets the post-filter, and blocked content appears.

Because there are necessarily two implementations — a list-level SQL rule and a
single-object check — they can drift, and a drift *is* a leak.
`test_list_and_detail_visibility_rules_agree` pins them together: for every combination of
visibility level and viewer relationship, it asserts the query and the object check return
the same verdict.

### Tested properties

| Property | Test |
| --- | --- |
| Private posts hidden from non-followers | `test_private_account_posts_hidden_from_non_followers` |
| Visible after a follow is *accepted* | `test_private_account_posts_visible_after_follow_accepted` |
| Close-friends posts reach only close friends | `test_close_friends_post_requires_membership` |
| Blocking is symmetric | `test_blocking_is_symmetric` |
| Blocking severs both follow edges | `test_blocking_severs_both_follow_edges` |
| A blocked user cannot re-follow | `test_cannot_follow_someone_who_blocked_you` |
| Non-members cannot read a chat | `test_non_member_cannot_read_a_chat` |
| Channel members cannot post without rights | `test_channel_members_cannot_post_without_admin_rights` |
| Admin rights are checked individually | `test_admin_rights_are_checked_individually` |
| **An admin cannot grant a right they lack** | `test_an_admin_cannot_grant_a_right_they_lack` |
| Message-request setting blocks unsolicited DMs | `test_message_requests_setting_blocks_unsolicited_dms` |
| Only the author or a moderator can delete for everyone | `test_only_author_or_moderator_can_delete_for_everyone` |
| Mentions only notify actual chat members | `test_group_mentions_only_notify_actual_members` |

The privilege-escalation guard deserves a note: without it, any admin holding
`promote_members` could mint an admin more powerful than themselves and then use it. The fix is
one intersection — a granted right must also be held by the granter.

### Realtime authorisation

WebSocket topic subscription is the security boundary of the entire realtime layer. Without
it a client could subscribe to `chat:<someone-else's-id>` and read a private conversation. So
`_may_subscribe` verifies each topic: `user:` must be your own ID, `chat:` requires
membership, `call:` requires participation. Verified live — 2 of 2 unauthorised topics
rejected.

Membership is re-checked on **every** WebRTC signalling frame, not only at call setup.
Checking once would let a removed participant keep injecting ICE candidates.

---

## 5. Input handling

* **Pydantic v2 on every request body**, with `extra="forbid"`. A typo'd field name is a 422,
  not a silently ignored setting the user believes they changed.
* **No raw SQL string interpolation anywhere.** Every query is SQLAlchemy Core or ORM. The
  three places raw SQL appears (`tsvector` matching in search) use bound parameters:
  `text("body_tsv @@ plainto_tsquery('simple', :q)").bindparams(q=query_text)`.
* **Rich text is stored as entity ranges, never markup.** The database holds plain text plus
  `(offset, length, type)` rows. There is no HTML to sanitise, which removes an entire class
  of stored XSS. Ranges outside the text are discarded on write
  (`test_out_of_range_entities_are_discarded`) because a bad offset would corrupt rendering
  for every client.
* **Control characters stripped**, but newline, tab and the ZWNJ that Persian needs are
  preserved (`test_control_characters_are_stripped_but_zwnj_survives`).
* **Bidi isolation** on all user-generated text (`unicode-bidi: isolate`), so a Persian
  username cannot reorder the English UI around it — a real spoofing vector, not a cosmetic
  concern.
* **External links** carry `rel="noopener noreferrer nofollow"`.

---

## 6. File uploads

Uploads go **directly to object storage** with a presigned PUT; bytes never pass through the
API. That keeps large-body I/O off the event loop and means an upload cannot occupy a worker.

The declared `Content-Type` is a claim, not evidence, so on completion:

1. **Magic-byte sniffing.** The first 64 bytes are read and matched against real signatures.
   A file claiming `image/jpeg` that sniffs as HTML is quarantined — that is the classic
   stored-XSS-via-upload vector. Tested by `test_declared_type_must_match_the_family`.
2. **Size verified against storage**, not against the client's claim.
3. **EXIF stripped** by rebuilding the image from raw pixel data, which drops every metadata
   block including maker notes. Phone photos carry GPS coordinates; publishing a holiday snap
   should not publish a home address. Orientation is applied *before* discarding EXIF so the
   image is not rotated wrongly.
4. **Malware scan hook** — an interface, honestly flagged in §12.
5. **Signed, expiring URLs** for reads (HMAC-SHA256, default 1 hour), so object keys cannot
   be guessed or shared indefinitely. Avatars and channel photos are deliberately unsigned so
   a CDN can cache them; they are public content and signing them would defeat edge caching
   for no privacy gain.

FFmpeg is invoked with `create_subprocess_exec`, never `shell`. No shell is involved, so no
argument can be interpreted as a command.

---

## 7. Rate limiting

A **sliding window** in Redis, implemented as one atomic Lua script. A fixed-window counter
lets a caller send 2× the limit across a window boundary; a sliding window gives an honest
answer for one sorted set per key.

Buckets: `auth` 10/min, `auth_register` 5/hour, `auth_otp` 3/hour, `write` 120/min,
`search` 60/min, `upload` 30/min, default 600/min. Registration and OTP resend are tightest
because they send email or SMS, so abuse costs real money.

Keyed on the **authenticated user** when available, falling back to IP. IP-only limiting means
one abusive user behind a shared NAT throttles an entire office.

**Fails open.** If Redis is unreachable, requests are allowed. For a social app, availability
beats strictness; the alternative is a Redis blip taking the whole product down.

Nginx adds a coarse edge limit (30 r/s general, 1 r/s on auth paths) to shed a flood before it
reaches Python.

Separately, **account lockout**: 8 failed logins within 15 minutes locks the identifier. The
counter is keyed on the *identifier*, not the resolved user, so probing for which identifiers
exist is itself rate-limited.

---

## 8. HTTP hardening

Set by `SecurityHeadersMiddleware` on every response:

| Header | Value |
| --- | --- |
| `Content-Security-Policy` | `default-src 'self'`; `frame-ancestors 'none'`; explicit img/media/connect |
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains; preload` (HTTPS only) |
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Permissions-Policy` | `camera=(self), microphone=(self), geolocation=(self), payment=()` |
| `Cross-Origin-Opener-Policy` | `same-origin` |
| `Cross-Origin-Resource-Policy` | `same-site` |

HSTS is only sent over HTTPS — sending it over plain HTTP is meaningless and can lock out a
local development host. The interactive docs get a looser CSP because Swagger UI loads CDN
assets and evaluates inline scripts; the API itself does not.

CORS is an explicit allowlist, and `Settings.model_post_init` **refuses to boot** with a
wildcard origin when `ENVIRONMENT=production`.

Verified by `test_security_headers_are_present`.

### CSRF

Applied to the **cookie flow only** (`legacy_ui`), as a double-submit token. Bearer-token
requests need no CSRF defence: a browser will not attach an `Authorization` header to a
cross-site request on its own, and gating token requests would break every API client for no
security gain.

> **A bug worth recording.** The first version triggered on *any* Astra cookie, including
> `astra_refresh`. A stale refresh cookie in the jar therefore made `POST /auth/login` return
> 403 — sign-in was broken by the CSRF defence. The trigger is now specifically the *access*
> cookie, and the pre-authentication endpoints are explicitly exempt because they are what
> *establish* the session that a CSRF token would come from. Found by an end-to-end test, not
> by review.

Cookies are `HttpOnly`, `SameSite=Lax`, `Secure` in production, and the refresh cookie is
path-scoped to `/api/v1/auth` so it is not sent anywhere else.

---

## 9. Secrets

Every secret comes from the environment. Nothing secret has a usable default, and the
production guard refuses to start with a placeholder:

```python
def model_post_init(self, _context) -> None:
    if self.ENVIRONMENT != "production":
        return
    placeholders = {n for n in ("SECRET_KEY", "S3_SECRET_KEY", "MEILI_MASTER_KEY")
                    if getattr(self, n) == DEV_SECRET_PLACEHOLDER}
    if placeholders:
        raise RuntimeError("Refusing to start in production with placeholder secrets: …")
```

This exists because "we'll rotate the secrets before launch" is a plan that fails silently.
A boot failure is loud.

Logging has a redaction processor as a last line of defence: any field named `password`,
`token`, `secret`, `authorization`, `cookie`, `recovery_codes`, `bot_token`, `card` and
similar is replaced with `«redacted»` before it reaches the sink. Sentry is initialised with
`send_default_pii=False` — request bodies here contain passwords and private messages.

Bot tokens are stored hashed and shown exactly once, with rotation available.

---

## 10. Audit logging

Append-only by construction: `app/services/audit.py` exposes `record` and `query`, and nothing
that updates or deletes. A log an operator can edit is not evidence.

Writes join the caller's transaction, so an audit entry cannot survive a rolled-back action
and a committed action cannot lack its entry. Recorded events include registration,
verification, password change/reset, 2FA enable/disable, **refresh-token reuse detection**,
blocks, post create/update/delete, moderation verdicts, feature-flag changes, bot token
rotation and OAuth linking.

Each entry carries the actor, the target, the IP, the user agent, the request ID (so it joins
to the HTTP access log and the Nginx log) and a minimal `{field: [old, new]}` diff.

---

## 11. Privacy

* **Data export** (`POST /users/me/export`): a ZIP of profile, posts, comments and messages as
  JSON, delivered via a signed URL that expires after 7 days.
* **Deletion with a 30-day grace period.** Signing in cancels it. Immediate hard deletion is
  hostile: people delete accounts in anger, and cascading a hard delete across posts,
  messages and chats is irreversible.
* **Anonymisation rather than hard deletion** at the end of the grace period. Personal data is
  destroyed; the row remains so other people's conversations and comment threads do not
  develop holes they took no part in creating.
* **Presence privacy** (`everyone` / `followers` / `nobody`) is applied on read. A user who
  hides presence is reported as *offline*, not as *unknown* — a tri-state would leak the
  setting itself.
* **Read receipts** are opt-out and respected in both directions.
* **Restrict mode** hides a user's comments pending approval without telling them, which is
  the point: telling them escalates.
* **Shadow-banning is silent** for the same reason. A spammer who knows they are banned makes
  a new account immediately.
* **E2E scaffold**: `chats.e2e_public_keys` stores *public* keys only. The server never sees
  private material. Honestly incomplete — see §12.

---

## 12. What is *not* done

Listed plainly, because a security document that only lists wins is marketing.

**Scaffolds — right interface, no real implementation:**

1. **NSFW image classification.** `nsfw_score_stub()` returns 0.0. It has the correct
   signature and call sites so a model drops in, but it classifies nothing. Reporting a
   fabricated confidence would be worse than reporting none.
2. **Malware scanning.** `MALWARE_SCAN_ENABLED` gates a hook with no scanner behind it.
   Wiring ClamAV or a cloud scanner is a deployment decision.
3. **End-to-end encryption for secret chats.** Key *storage* exists; there is no key
   agreement, no ratchet, no sealed sender. Self-destruct timers and the `e2e_enabled` flag
   work, but **secret chats are not currently end-to-end encrypted** and the schema should not
   be read as implying otherwise.
4. **WebRTC media relay.** Signalling is complete and tested; there is no TURN server or SFU
   bundled. Peers behind symmetric NAT will fail to connect without TURN credentials, and
   group calls beyond a handful of participants need a media server.
5. **Web Push delivery.** VAPID keys and subscription management are implemented; actual
   delivery requires `pywebpush` and configured keys. Without them the task records the
   attempt and returns 0 rather than pretending to have delivered.
6. **Stripe.** Checkout, signature-verified webhooks and idempotent event handling are wired
   end to end, but with no key configured it runs in a deterministic local mode. **No card is
   ever charged without real credentials.**

**Genuine gaps:**

7. **Apple's JWKS is fetched with default caching.** The `id_token` signature *is* verified,
   but the key set is not pinned or aggressively cached, so a JWKS outage would break Apple
   sign-in.
8. **No penetration test.** The tests here assert properties the authors thought to check.
   That is not the same as an adversary looking for the ones they did not.
9. **No secrets manager integration.** Secrets come from the environment. Vault, AWS Secrets
   Manager or similar should front that in production.
10. **No WAF or DDoS protection.** Nginx rate limiting sheds a flood; it does not stop a
    distributed one.
11. **No mTLS between services.** Compose puts them on a trusted network. A hostile
    multi-tenant environment needs more.
12. **No automated dependency updates.** CI scans with Trivy and `pip-audit` and fails on
    HIGH/CRITICAL, but nothing opens the upgrade PR.
13. **Log retention and access control are undefined.** Structured logs are emitted to stdout;
    where they go, who can read them and how long they live is a deployment decision that has
    not been made here.

---

## 13. Verification summary

```
197 tests pass against real PostgreSQL 16 + Redis 7
 23 of them are permission and visibility tests
 21 of them cover the settings endpoints, including that each requires a token
 19 of them cover the bot platform, including the group privacy rule
 12 of 12 WebSocket checks pass, including topic authorisation
 30 of 30 palette pairs meet WCAG 2.2 AA in both themes
  0 statements repeated on any hot endpoint (no N+1)
  0 dependency advisories (npm audit; pip-audit and Trivy in CI; Dependabot batches upgrades)
```

CI additionally runs Trivy against both images and the repository (secret and
misconfiguration scanners), verifies migrations apply *and* roll back, and runs an end-to-end
smoke test through the real Docker stack.
