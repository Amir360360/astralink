# AstraSocial — API Reference

Base URL: `/api/v1`. Interactive OpenAPI: `/docs` (Swagger) and `/redoc`.

**Auth column legend**

| Symbol | Meaning |
| --- | --- |
| — | Public, no token |
| 🔑 | Valid access token required |
| 🔒 | Access token + object-level ownership/permission check |
| 👮 | Staff/admin scope required |
| 🤖 | Bot token (`Authorization: Bot <token>`) |

All list endpoints return the envelope:

```json
{
  "items": [ ... ],
  "next_cursor": "eyJrIjoiMjAyNi0wNy0yN1QxMjowMDowMFoiLCJpIjoiMDE5..." ,
  "has_more": true
}
```

`next_cursor` is an opaque base64 blob encoding the sort tuple. Pass it back as `?cursor=`.
There is no `page`/`offset` parameter anywhere by design (see ARCHITECTURE D5).

---

## Authentication & sessions

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/auth/register` | — | Create account (email or phone + username), send OTP |
| POST | `/auth/verify` | — | Confirm email/phone with 6-digit OTP |
| POST | `/auth/resend-otp` | — | Re-send verification code (rate limited 3/h) |
| POST | `/auth/login` | — | Exchange credentials for access + refresh; returns `mfa_required` if 2FA on |
| POST | `/auth/login/mfa` | — | Complete login with TOTP or recovery code |
| POST | `/auth/refresh` | — | Rotate refresh token; reuse detection revokes the family |
| POST | `/auth/logout` | 🔑 | Revoke the current device session |
| POST | `/auth/logout-all` | 🔑 | Revoke every session for the user |
| POST | `/auth/password/forgot` | — | Send reset token |
| POST | `/auth/password/reset` | — | Consume reset token, set new password, revoke sessions |
| POST | `/auth/password/change` | 🔑 | Change password with current-password proof |
| POST | `/auth/2fa/setup` | 🔑 | Generate TOTP secret + provisioning URI |
| POST | `/auth/2fa/enable` | 🔑 | Verify first code, return 10 recovery codes |
| POST | `/auth/2fa/disable` | 🔑 | Disable 2FA (password required) |
| GET | `/auth/sessions` | 🔑 | List device sessions with IP, UA, last-seen |
| DELETE | `/auth/sessions/{id}` | 🔒 | Revoke one device session |
| GET | `/auth/oauth/{provider}/start` | — | Begin Google/Apple OAuth (`provider` ∈ google, apple) |
| GET | `/auth/oauth/{provider}/callback` | — | Exchange code, link or create account |

## Users & profiles

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/users/me` | 🔑 | Full private profile of the caller |
| PATCH | `/users/me` | 🔑 | Update bio, links, pronouns, privacy, accent colour |
| GET | `/users/{username}` | — | Public profile (gated by privacy + block) |
| GET | `/users/{username}/posts` | — | Profile grid, keyset paginated |
| GET | `/users/{username}/reels` | — | Reels tab |
| GET | `/users/{username}/tagged` | — | Posts the user is tagged in |
| PUT | `/users/me/avatar` | 🔑 | Attach a processed media object as avatar |
| PUT | `/users/me/cover` | 🔑 | Attach cover image |
| POST | `/users/me/deactivate` | 🔑 | Soft-deactivate |
| POST | `/users/me/delete` | 🔑 | Schedule deletion (30-day grace) |
| POST | `/users/me/export` | 🔑 | Request GDPR data export (async, emailed link) |
| GET | `/users/me/blocked` | 🔑 | Blocked users |
| GET | `/users/me/muted` | 🔑 | Muted users |
| POST | `/users/{id}/block` | 🔑 | Block (also force-unfollows both directions) |
| DELETE | `/users/{id}/block` | 🔑 | Unblock |
| POST | `/users/{id}/mute` | 🔑 | Mute posts and/or stories |
| DELETE | `/users/{id}/mute` | 🔑 | Unmute |
| POST | `/users/{id}/restrict` | 🔑 | Restrict mode (comments hidden pending approval) |
| GET | `/users/me/close-friends` | 🔑 | Close-friends list |
| PUT | `/users/me/close-friends` | 🔑 | Replace close-friends list |

## Follow graph

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/follows/{user_id}` | 🔑 | Follow, or create a request for private accounts |
| DELETE | `/follows/{user_id}` | 🔑 | Unfollow |
| GET | `/follows/{user_id}/followers` | — | Followers list (privacy gated) |
| GET | `/follows/{user_id}/following` | — | Following list |
| GET | `/follows/requests` | 🔑 | Incoming follow requests |
| POST | `/follows/requests/{id}/accept` | 🔒 | Accept request |
| POST | `/follows/requests/{id}/reject` | 🔒 | Reject request |
| GET | `/follows/mutuals/{user_id}` | 🔑 | Mutual followers with another user |
| DELETE | `/follows/followers/{user_id}` | 🔑 | Remove a follower |

## Media

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/media/upload-intent` | 🔑 | Validate + return presigned PUT URL and `media_id` |
| POST | `/media/{id}/complete` | 🔒 | Mark upload finished, enqueue processing |
| POST | `/media/{id}/chunk` | 🔒 | Resumable chunk append (large files / no-presign mode) |
| GET | `/media/{id}` | 🔒 | Media metadata: state, renditions, blurhash, dimensions |
| DELETE | `/media/{id}` | 🔒 | Delete unattached media |

## Posts, carousels, reels

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/posts` | 🔑 | Create post (image/carousel/video/reel), optionally scheduled |
| GET | `/posts/{id}` | — | Post detail with author, media, counters, viewer state |
| PATCH | `/posts/{id}` | 🔒 | Edit caption/alt/location; appends to edit history |
| DELETE | `/posts/{id}` | 🔒 | Soft delete |
| GET | `/posts/{id}/edit-history` | 🔒 | Prior caption versions |
| POST | `/posts/{id}/archive` | 🔒 | Archive (hidden from grid, kept for owner) |
| POST | `/posts/{id}/unarchive` | 🔒 | Restore |
| POST | `/posts/{id}/pin` | 🔒 | Pin to profile (max 3) |
| DELETE | `/posts/{id}/pin` | 🔒 | Unpin |
| GET | `/posts/{id}/likes` | — | Users who liked |
| GET | `/posts/{id}/insights` | 🔒 | Reach, impressions, saves, profile visits |
| POST | `/posts/{id}/view` | 🔑 | Register a view (HyperLogLog deduped) |
| GET | `/reels` | — | Vertical reel feed, ranked, cursor paginated |
| POST | `/reels/{id}/remix` | 🔑 | Create a remix referencing the source reel |
| GET | `/reels/audio/{audio_id}` | — | Reels using an audio track |

## Engagement

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/likes/{target_type}/{target_id}` | 🔑 | Idempotent like (`post`, `comment`, `story`, `message`) |
| DELETE | `/likes/{target_type}/{target_id}` | 🔑 | Unlike |
| GET | `/posts/{id}/comments` | — | Top-level comments with reply previews |
| POST | `/posts/{id}/comments` | 🔑 | Comment (respects keyword filters + restrict mode) |
| GET | `/comments/{id}/replies` | — | Replies to a comment |
| PATCH | `/comments/{id}` | 🔒 | Edit own comment |
| DELETE | `/comments/{id}` | 🔒 | Delete (author or post owner) |
| POST | `/comments/{id}/approve` | 🔒 | Approve a restricted comment |
| POST | `/posts/{id}/comments/disable` | 🔒 | Turn comments off |
| GET | `/saves/collections` | 🔑 | Saved collections |
| POST | `/saves/collections` | 🔑 | Create collection |
| POST | `/saves/{post_id}` | 🔑 | Save to a collection |
| DELETE | `/saves/{post_id}` | 🔑 | Unsave |
| POST | `/posts/{id}/share` | 🔑 | Share to chat or story |
| POST | `/posts/{id}/repost` | 🔑 | Repost with attribution |

## Stories

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/stories/tray` | 🔑 | Story tray: unseen-first, close friends surfaced |
| POST | `/stories` | 🔑 | Create story with stickers, 24 h expiry |
| GET | `/stories/{id}` | 🔒 | Story detail (records a view) |
| DELETE | `/stories/{id}` | 🔒 | Delete story |
| GET | `/stories/{id}/viewers` | 🔒 | Viewer list with reactions |
| POST | `/stories/{id}/react` | 🔑 | Quick emoji reaction |
| POST | `/stories/{id}/reply` | 🔑 | Reply — delivered as a DM |
| POST | `/stories/{id}/vote` | 🔑 | Answer poll/quiz/slider sticker |
| GET | `/stories/highlights/{user_id}` | — | Highlights |
| POST | `/stories/highlights` | 🔑 | Create highlight |
| PATCH | `/stories/highlights/{id}` | 🔒 | Rename / reorder / change cover |

## Feed, explore, search

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/feed` | 🔑 | Ranked home timeline. `?explain=true` returns score breakdown |
| GET | `/feed/following` | 🔑 | Strictly chronological following-only feed |
| POST | `/feed/seen` | 🔑 | Report seen post IDs (drives the seen penalty) |
| GET | `/explore` | 🔑 | Personalised explore grid |
| GET | `/explore/trending` | — | Trending hashtags with velocity |
| GET | `/explore/suggested-users` | 🔑 | Co-follow-graph suggestions with reasons |
| GET | `/explore/topics/{slug}` | — | Topic cluster |
| GET | `/hashtags/{tag}` | — | Hashtag page: top + recent |
| GET | `/search` | 🔑 | Unified search across users, hashtags, posts, channels, messages |
| GET | `/search/users` | 🔑 | Scoped user search |
| GET | `/search/messages` | 🔑 | Message search, restricted to the caller's chats |
| GET | `/search/recent` | 🔑 | Recent searches |
| DELETE | `/search/recent` | 🔑 | Clear recent searches |

## Chats, groups, channels

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/chats` | 🔑 | Chat list: last message, unread count, pin, mute, folder |
| POST | `/chats/direct` | 🔑 | Open or reuse a 1:1 chat |
| POST | `/chats/group` | 🔑 | Create group |
| GET | `/chats/{id}` | 🔒 | Chat detail with my membership and permissions |
| PATCH | `/chats/{id}` | 🔒 | Title, about, photo, slow mode, forum mode, permissions |
| DELETE | `/chats/{id}` | 🔒 | Delete/leave |
| GET | `/chats/{id}/members` | 🔒 | Members with roles |
| POST | `/chats/{id}/members` | 🔒 | Add members |
| DELETE | `/chats/{id}/members/{user_id}` | 🔒 | Kick |
| PATCH | `/chats/{id}/members/{user_id}` | 🔒 | Promote/demote, granular admin rights |
| POST | `/chats/{id}/members/{user_id}/ban` | 🔒 | Ban |
| POST | `/chats/{id}/members/{user_id}/mute` | 🔒 | Restrict from sending |
| POST | `/chats/{id}/leave` | 🔑 | Leave |
| POST | `/chats/{id}/invite-links` | 🔒 | Create invite link (expiry, member limit, approval) |
| GET | `/chats/{id}/invite-links` | 🔒 | List links |
| DELETE | `/chats/invite-links/{id}` | 🔒 | Revoke link |
| POST | `/chats/join/{invite_code}` | 🔑 | Join by link |
| GET | `/chats/{id}/join-requests` | 🔒 | Pending approvals |
| POST | `/chats/{id}/join-requests/{uid}/approve` | 🔒 | Approve |
| GET | `/chats/{id}/topics` | 🔒 | Forum topics |
| POST | `/chats/{id}/topics` | 🔒 | Create topic |
| PATCH | `/chats/topics/{id}` | 🔒 | Rename / close / pin topic |
| POST | `/chats/{id}/pin` | 🔑 | Pin chat in list |
| POST | `/chats/{id}/mute` | 🔑 | Mute chat |
| POST | `/chats/{id}/archive` | 🔑 | Archive chat |
| PUT | `/chats/{id}/wallpaper` | 🔑 | Per-chat wallpaper |
| PUT | `/chats/{id}/draft` | 🔑 | Cloud draft (synced across devices) |
| GET | `/chats/folders` | 🔑 | Chat folders |
| POST | `/chats/folders` | 🔑 | Create folder with include/exclude rules |
| POST | `/channels` | 🔑 | Create channel |
| GET | `/channels/{username}` | — | Public channel view |
| POST | `/channels/{id}/subscribe` | 🔑 | Subscribe |
| DELETE | `/channels/{id}/subscribe` | 🔑 | Unsubscribe |
| PUT | `/channels/{id}/discussion` | 🔒 | Link a discussion group |
| GET | `/channels/{id}/subscribers` | 🔒 | Subscriber list |

## Messages

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/chats/{id}/messages` | 🔒 | History, keyset paginated, bidirectional |
| POST | `/chats/{id}/messages` | 🔒 | Send (text/media/voice/video-note/file/album/sticker) |
| GET | `/messages/{id}` | 🔒 | Single message |
| PATCH | `/messages/{id}` | 🔒 | Edit text and entities |
| DELETE | `/messages/{id}` | 🔒 | `?for_everyone=true\|false` |
| POST | `/messages/{id}/forward` | 🔑 | Forward to chats, with attribution |
| POST | `/messages/{id}/pin` | 🔒 | Pin in chat |
| POST | `/messages/{id}/star` | 🔑 | Save to Saved Messages |
| POST | `/messages/{id}/reactions` | 🔒 | Add/toggle reaction |
| DELETE | `/messages/{id}/reactions` | 🔒 | Remove reaction |
| GET | `/messages/{id}/reactions` | 🔒 | Who reacted |
| POST | `/chats/{id}/read` | 🔒 | Mark read up to a message ID |
| GET | `/messages/{id}/read-by` | 🔒 | Per-member read receipts |
| POST | `/chats/{id}/messages/scheduled` | 🔒 | Schedule a send |
| GET | `/chats/{id}/messages/scheduled` | 🔒 | List scheduled |
| PUT | `/chats/{id}/self-destruct` | 🔒 | Secret-chat TTL timer |
| GET | `/chats/{id}/messages/search` | 🔒 | In-chat search with jump context |

## Calls

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/calls` | 🔑 | Start a call, returns ICE servers |
| POST | `/calls/{id}/answer` | 🔒 | Accept |
| POST | `/calls/{id}/decline` | 🔒 | Decline |
| POST | `/calls/{id}/end` | 🔒 | Hang up |
| GET | `/calls/history` | 🔑 | Call log |

SDP/ICE exchange happens over WebSocket (`call.*` frames), not REST.

## Notifications

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/notifications` | 🔑 | Notification centre, batched |
| GET | `/notifications/unread-count` | 🔑 | Badge count |
| POST | `/notifications/read` | 🔑 | Mark read (all or by ID list) |
| GET | `/notifications/preferences` | 🔑 | Granular preferences |
| PUT | `/notifications/preferences` | 🔑 | Update preferences |
| POST | `/notifications/push/subscribe` | 🔑 | Register a Web Push subscription |
| DELETE | `/notifications/push/subscribe` | 🔑 | Unregister |
| GET | `/notifications/push/vapid-key` | — | VAPID public key |

## Moderation & admin

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/moderation/reports` | 🔑 | Report post/user/message/channel/comment |
| GET | `/moderation/reports/mine` | 🔑 | My reports and their status |
| POST | `/moderation/appeals` | 🔑 | Appeal an enforcement action |
| GET | `/admin/reports` | 👮 | Moderation queue, filterable, priority-ordered |
| POST | `/admin/reports/{id}/resolve` | 👮 | Resolve with an action |
| POST | `/admin/users/{id}/shadow-ban` | 👮 | Shadow-ban |
| POST | `/admin/users/{id}/suspend` | 👮 | Suspend |
| GET | `/admin/users` | 👮 | User search/admin list |
| GET | `/admin/metrics` | 👮 | DAU, posts/day, report backlog, queue depth |
| GET | `/admin/audit-log` | 👮 | Immutable audit trail |
| GET | `/admin/feature-flags` | 👮 | Flags with rollout percentage |
| PUT | `/admin/feature-flags/{key}` | 👮 | Update flag |
| POST | `/admin/announcements` | 👮 | Broadcast announcement |

## Monetization

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/payments/products` | — | Subscription tiers and tip presets |
| POST | `/payments/checkout` | 🔑 | Create a checkout session (Stripe-ready) |
| POST | `/payments/webhook` | — | Stripe webhook, signature verified |
| GET | `/payments/subscriptions` | 🔑 | My subscriptions |
| DELETE | `/payments/subscriptions/{id}` | 🔒 | Cancel |
| POST | `/payments/tips` | 🔑 | Tip a creator |
| GET | `/payments/earnings` | 🔑 | Creator earnings summary |
| GET | `/ads/slots` | 🔑 | Ad slots for feed injection |

## Bots

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/bots` | 🔑 | Register a bot, returns token once |
| GET | `/bots` | 🔑 | My bots |
| PATCH | `/bots/{id}` | 🔒 | Update name, commands, webhook URL |
| POST | `/bots/{id}/token/rotate` | 🔒 | Rotate token |
| POST | `/bots/{id}/webhook` | 🔒 | Set/clear webhook |
| GET | `/bots/updates` | 🤖 | Long-poll updates (polling mode) |
| POST | `/bots/send-message` | 🤖 | Send as bot, with inline keyboards |
| POST | `/bots/answer-callback` | 🤖 | Answer an inline-keyboard callback |

## Insights & system

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| GET | `/insights/account` | 🔑 | Reach, impressions, profile visits, follower delta |
| GET | `/insights/audience` | 🔑 | Follower growth series, best-time-to-post heatmap |
| GET | `/healthz` | — | Liveness |
| GET | `/readyz` | — | Readiness: DB, Redis, search, object store |
| GET | `/metrics` | — | Prometheus exposition |

---

<a id="websocket-protocol"></a>

## WebSocket protocol

Connect: `wss://host/ws?token=<access_token>` (or `Authorization` header).
One socket carries every chat, presence stream and notification.

Every frame is JSON:

```json
{ "t": "message.new", "id": "c-17", "d": { ... }, "ts": 1753600000123 }
```

`t` = type, `d` = payload, `id` = optional client correlation ID echoed in the ack,
`ts` = server milliseconds. Compact keys keep frames small on mobile networks.

### Client → server

| Type | Payload | Purpose |
| --- | --- | --- |
| `ping` | — | Heartbeat; server replies `pong` |
| `subscribe` | `{topics: ["chat:<id>", "user:<id>"]}` | Add topics to this socket |
| `unsubscribe` | `{topics: [...]}` | Drop topics |
| `message.send` | `{chat_id, text, entities?, reply_to?, media_ids?, client_id}` | Send; server acks with the persisted ID |
| `message.edit` | `{message_id, text, entities?}` | Edit |
| `message.delete` | `{message_id, for_everyone}` | Delete |
| `message.read` | `{chat_id, up_to_id}` | Read receipt |
| `typing.start` | `{chat_id, kind}` | `kind` ∈ text, voice, photo, video |
| `typing.stop` | `{chat_id}` | Stop typing |
| `reaction.toggle` | `{message_id, emoji}` | Toggle reaction |
| `presence.set` | `{state}` | `online` / `away` |
| `call.offer` | `{call_id, sdp}` | WebRTC offer |
| `call.answer` | `{call_id, sdp}` | WebRTC answer |
| `call.ice` | `{call_id, candidate}` | ICE candidate |
| `call.end` | `{call_id}` | Hang up |

### Server → client

| Type | Payload | Purpose |
| --- | --- | --- |
| `hello` | `{user_id, session_id, server_time, topics}` | Sent immediately after auth |
| `pong` | `{ts}` | Heartbeat reply |
| `ack` | `{id, message_id, chat_id, created_at}` | Confirms a `message.send`; replaces the optimistic row |
| `error` | `{id?, code, message}` | Frame-level error; does not close the socket |
| `message.new` | full message object | New message in a subscribed chat |
| `message.edited` | `{message_id, text, entities, edited_at}` | Edit |
| `message.deleted` | `{message_id, chat_id, for_everyone}` | Deletion |
| `message.read` | `{chat_id, user_id, up_to_id}` | Someone read up to a point |
| `typing` | `{chat_id, user_id, kind, until}` | Typing indicator with an expiry |
| `presence` | `{user_id, state, last_seen_at?}` | Presence change (privacy-filtered) |
| `reaction` | `{message_id, emoji, user_id, added}` | Reaction change |
| `chat.updated` | partial chat object | Title, photo, permissions, unread |
| `notification.new` | notification object | Realtime notification |
| `media.ready` | `{media_id, renditions}` | Transcode finished |
| `post.new` | `{post_id, author_id}` | New post from someone you follow |
| `story.new` | `{story_id, author_id}` | New story |
| `call.incoming` | `{call_id, from, kind}` | Incoming call |
| `call.offer` / `call.answer` / `call.ice` | signalling payload | Relayed WebRTC signalling |
| `call.ended` | `{call_id, reason, duration}` | Call over |
| `resync` | `{scope}` | Backpressure or gap: client should refetch via REST |

### Reliability rules

* **Heartbeat** — the client sends `ping` every 25 s. Missing two consecutive `pong`s means
  reconnect. The server closes sockets idle beyond 60 s.
* **Reconnect** — exponential backoff `min(30s, 0.5s · 2^n)` with ±20 % jitter.
* **Offline queue** — the client persists unsent frames (IndexedDB) and replays them on
  reconnect. `client_id` makes `message.send` idempotent, so a replay cannot duplicate.
* **Gap recovery** — on reconnect the client sends its last known message ID per chat; the
  server either streams the delta or answers `resync` when the gap is too large.
* **Priority** — under backpressure the server drops `typing` and `presence` before
  `message.*`, and never drops `ack`.
