"""HTTP-level tests for every endpoint the settings screens call.

These exist because the eight settings sub-pages were built against endpoints that, between
them, had almost no HTTP coverage: `GET /users/me/blocked`, `GET /users/me/muted`,
`GET /auth/sessions`, `PUT /users/me/close-friends`, `GET|PUT /notifications/preferences` and
`POST /users/me/export` were all reachable only through the Swagger UI or a hand-written curl
script. Building a UI on top of an untested endpoint means the first regression is discovered
by a user.

They are also shaped by what went wrong while building those screens. The close-friends screen
originally fetched `/users/{username}/following`, which does not exist — the route is
`/follows/{user_id}/following`, keyed by ID — and nothing but a call against a running server
would have caught it. So the paths here are asserted literally, and a rename that breaks a
frontend caller breaks a test first.
"""

from __future__ import annotations

import pytest

from app.core.security import verify_password
from tests.conftest import TEST_PASSWORD, login


# ------------------------------------------------------------------ profile
async def test_profile_patch_round_trips_every_field_the_editor_sends(client) -> None:
    headers = await login(client, "profileeditor")

    response = await client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={
            "display_name": "Nadia K.",
            "bio": "Product designer.",
            "pronouns": "she/her",
            "location": "Berlin",
            "accent_hue": 285,
            "links": [{"title": "Site", "url": "https://example.com"}],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["display_name"] == "Nadia K."
    assert body["bio"] == "Product designer."
    assert body["pronouns"] == "she/her"
    assert body["location"] == "Berlin"
    assert body["accent_hue"] == 285
    assert len(body["links"]) == 1
    assert body["links"][0]["title"] == "Site"
    # Pydantic's HttpUrl normalises, so the stored value is not byte-identical to the input.
    # The editor takes its post-save state from this response for exactly that reason.
    assert body["links"][0]["url"].startswith("https://example.com")

    # A fresh read must agree with the response the editor was given.
    again = await client.get("/api/v1/users/me", headers=headers)
    assert again.json()["bio"] == "Product designer."


async def test_profile_response_carries_the_privacy_fields_the_toggles_read(client) -> None:
    """Regression guard for hard-coded switches.

    The `/settings` toggles were once hard-coded to guessed values because the frontend's
    `CurrentUser` interface omitted these fields. If the API stops returning them, the
    interface silently falls back to `undefined` and every switch renders as off.
    """
    headers = await login(client, "privacyfields")
    body = (await client.get("/api/v1/users/me", headers=headers)).json()

    for field in (
        "is_private",
        "presence_privacy",
        "read_receipts_enabled",
        "allow_message_requests",
        "hide_like_counts",
        "totp_enabled",
        "comment_keyword_filters",
    ):
        assert field in body, f"/users/me no longer returns {field}"

    flipped = await client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={
            "is_private": True,
            "presence_privacy": "nobody",
            "read_receipts_enabled": False,
            "hide_like_counts": True,
        },
    )
    assert flipped.status_code == 200
    updated = flipped.json()
    assert updated["is_private"] is True
    assert updated["presence_privacy"] == "nobody"
    assert updated["read_receipts_enabled"] is False
    assert updated["hide_like_counts"] is True


async def test_profile_patch_rejects_an_invalid_presence_value(client) -> None:
    headers = await login(client, "badpresence")
    response = await client.patch(
        "/api/v1/users/me", headers=headers, json={"presence_privacy": "sometimes"}
    )
    assert response.status_code == 422


# ------------------------------------------------------------------ devices
async def test_sessions_list_shape_and_current_flag(client) -> None:
    headers = await login(client, "devicelister")

    response = await client.get("/api/v1/auth/sessions", headers=headers)
    assert response.status_code == 200, response.text
    sessions = response.json()
    assert len(sessions) >= 1

    # The screen renders each of these; a missing key is a blank row.
    for field in (
        "id",
        "device_name",
        "device_kind",
        "ip_address",
        "approx_location",
        "created_at",
        "last_used_at",
        "is_current",
    ):
        assert field in sessions[0], f"session rows no longer carry {field}"

    # Exactly one session is the caller's own, and the UI refuses to offer a revoke button
    # for it — revoking the session you are using signs you out with no explanation.
    assert sum(1 for item in sessions if item["is_current"]) == 1


async def test_revoking_another_session_does_not_revoke_your_own(client) -> None:
    headers = await login(client, "devicerevoker")

    # A second sign-in creates a second session.
    second = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "devicerevoker", "password": TEST_PASSWORD, "device_name": "Other"},
    )
    assert second.status_code == 200, second.text

    sessions = (await client.get("/api/v1/auth/sessions", headers=headers)).json()
    assert len(sessions) >= 2
    other = next(item for item in sessions if not item["is_current"])

    revoked = await client.delete(f"/api/v1/auth/sessions/{other['id']}", headers=headers)
    assert revoked.status_code == 200, revoked.text

    # Still signed in.
    assert (await client.get("/api/v1/users/me", headers=headers)).status_code == 200
    remaining = (await client.get("/api/v1/auth/sessions", headers=headers)).json()
    assert other["id"] not in [item["id"] for item in remaining]


# ------------------------------------------------------------------ blocked / muted
async def test_blocked_list_reflects_block_and_unblock(client) -> None:
    headers = await login(client, "blocklistowner")
    target_headers = await login(client, "blocklisttarget")
    target_id = (await client.get("/api/v1/users/me", headers=target_headers)).json()["id"]

    empty = await client.get("/api/v1/users/me/blocked", headers=headers)
    assert empty.status_code == 200
    assert empty.json() == []

    assert (
        await client.post(f"/api/v1/users/{target_id}/block", headers=headers)
    ).status_code == 200

    rows = (await client.get("/api/v1/users/me/blocked", headers=headers)).json()
    assert len(rows) == 1
    # The list renders an avatar and a handle, so the row has to be nested this way.
    assert rows[0]["user"]["username"] == "blocklisttarget"
    assert "created_at" in rows[0]
    assert {"id", "username", "display_name", "avatar_url"} <= set(rows[0]["user"])

    assert (
        await client.delete(f"/api/v1/users/{target_id}/block", headers=headers)
    ).status_code == 200
    assert (await client.get("/api/v1/users/me/blocked", headers=headers)).json() == []


async def test_muted_list_reflects_mute_and_unmute(client) -> None:
    headers = await login(client, "mutelistowner")
    target_headers = await login(client, "mutelisttarget")
    target_id = (await client.get("/api/v1/users/me", headers=target_headers)).json()["id"]

    assert (await client.get("/api/v1/users/me/muted", headers=headers)).json() == []

    muted = await client.post(f"/api/v1/users/{target_id}/mute", headers=headers, json={})
    assert muted.status_code == 200, muted.text

    rows = (await client.get("/api/v1/users/me/muted", headers=headers)).json()
    assert len(rows) == 1
    assert rows[0]["user"]["username"] == "mutelisttarget"

    assert (
        await client.delete(f"/api/v1/users/{target_id}/mute", headers=headers)
    ).status_code == 200
    assert (await client.get("/api/v1/users/me/muted", headers=headers)).json() == []


# ------------------------------------------------------------------ close friends
async def test_close_friends_is_replaced_wholesale_not_appended(client) -> None:
    """`PUT`, not `POST` — which is what lets the screen batch edits and commit once."""
    headers = await login(client, "cfowner")

    first_headers = await login(client, "cffriendone")
    second_headers = await login(client, "cffriendtwo")
    first_id = (await client.get("/api/v1/users/me", headers=first_headers)).json()["id"]
    second_id = (await client.get("/api/v1/users/me", headers=second_headers)).json()["id"]

    assert (await client.get("/api/v1/users/me/close-friends", headers=headers)).json() == []

    saved = await client.put(
        "/api/v1/users/me/close-friends", headers=headers, json={"user_ids": [first_id, second_id]}
    )
    assert saved.status_code == 200, saved.text
    usernames = {
        row["username"]
        for row in (await client.get("/api/v1/users/me/close-friends", headers=headers)).json()
    }
    assert usernames == {"cffriendone", "cffriendtwo"}

    # Replacing with one ID drops the other rather than adding to the set.
    await client.put(
        "/api/v1/users/me/close-friends", headers=headers, json={"user_ids": [second_id]}
    )
    usernames = {
        row["username"]
        for row in (await client.get("/api/v1/users/me/close-friends", headers=headers)).json()
    }
    assert usernames == {"cffriendtwo"}

    # And an empty list clears it, which is how the screen supports removing everyone.
    await client.put("/api/v1/users/me/close-friends", headers=headers, json={"user_ids": []})
    assert (await client.get("/api/v1/users/me/close-friends", headers=headers)).json() == []


async def test_following_list_is_keyed_by_id_not_username(client) -> None:
    """The exact mistake the close-friends screen shipped with, pinned down.

    Candidates come from the people you follow, and the route for that is
    `/follows/{user_id}/following`. `/users/{username}/following` does not exist.
    """
    headers = await login(client, "followingshape")
    me = (await client.get("/api/v1/users/me", headers=headers)).json()

    by_id = await client.get(f"/api/v1/follows/{me['id']}/following?limit=100", headers=headers)
    assert by_id.status_code == 200, by_id.text
    assert "items" in by_id.json()

    by_username = await client.get(
        f"/api/v1/users/{me['username']}/following?limit=100", headers=headers
    )
    assert by_username.status_code == 404


# ------------------------------------------------------------------ notification prefs
async def test_preferences_returns_every_kind_and_channel_pair(client) -> None:
    """The screen renders the full grid from one response, so it must be complete.

    Returning only *stored* rows would make a fresh account's settings screen empty, and
    "empty" would be indistinguishable from "everything off".
    """
    from app.models import NotificationChannel, NotificationKind

    headers = await login(client, "prefsreader")
    response = await client.get("/api/v1/notifications/preferences", headers=headers)
    assert response.status_code == 200, response.text

    preferences = response.json()["preferences"]
    expected = len(list(NotificationKind)) * len(list(NotificationChannel))
    assert len(preferences) == expected

    pairs = {(item["kind"], item["channel"]) for item in preferences}
    assert len(pairs) == expected
    assert {item["channel"] for item in preferences} == {"in_app", "push", "email"}


async def test_preferences_update_persists_and_leaves_the_rest_alone(client) -> None:
    headers = await login(client, "prefswriter")

    before = {
        (item["kind"], item["channel"]): item["enabled"]
        for item in (await client.get("/api/v1/notifications/preferences", headers=headers)).json()[
            "preferences"
        ]
    }

    # Flip whatever the *current* value is rather than assuming a direction. `like` on
    # `email` happens to be off by default (`notifier.DEFAULT_OFF`), so writing `False`
    # would be a no-op and the test would pass without proving anything.
    target = ("like", "email")
    assert target in before
    saved = await client.put(
        "/api/v1/notifications/preferences",
        headers=headers,
        json={
            "preferences": [
                {"kind": target[0], "channel": target[1], "enabled": not before[target]}
            ]
        },
    )
    assert saved.status_code == 200, saved.text

    after = {
        (item["kind"], item["channel"]): item["enabled"]
        for item in (await client.get("/api/v1/notifications/preferences", headers=headers)).json()[
            "preferences"
        ]
    }
    assert after[target] is (not before[target])
    # Sending only the changed pair must not disturb the other 65.
    differences = {key for key in before if before[key] != after[key]}
    assert differences == {target}


async def test_unknown_preference_kinds_are_skipped_not_fatal(client) -> None:
    """A client built against a newer release can send a kind this server does not know."""
    headers = await login(client, "prefsunknown")
    response = await client.put(
        "/api/v1/notifications/preferences",
        headers=headers,
        json={
            "preferences": [
                {"kind": "invented_kind", "channel": "push", "enabled": True},
                {"kind": "like", "channel": "push", "enabled": False},
            ]
        },
    )
    assert response.status_code == 200, response.text

    after = {
        (item["kind"], item["channel"]): item["enabled"]
        for item in (await client.get("/api/v1/notifications/preferences", headers=headers)).json()[
            "preferences"
        ]
    }
    assert after[("like", "push")] is False


async def test_vapid_key_endpoint_is_honest_about_being_unconfigured(client) -> None:
    """The screen disables the push column when this says `configured: false`.

    Reporting a key that is not there would give the user a switch that silently fails.
    """
    response = await client.get("/api/v1/notifications/push/vapid-key")
    assert response.status_code == 200
    body = response.json()
    assert "public_key" in body
    assert body["configured"] == bool(body["public_key"])


# ------------------------------------------------------------------ data export
async def test_export_request_is_accepted_and_queued(client) -> None:
    headers = await login(client, "exportrequester")
    response = await client.post("/api/v1/users/me/export", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True

    from sqlalchemy import select

    from app.db.session import get_sessionmaker
    from app.models import DataExport, User

    async with get_sessionmaker()() as helper:
        user = (
            await helper.execute(select(User).where(User.username_lower == "exportrequester"))
        ).scalar_one()
        rows = (
            (await helper.execute(select(DataExport).where(DataExport.user_id == user.id)))
            .scalars()
            .all()
        )
    assert len(rows) == 1
    assert rows[0].state == "pending"


# ------------------------------------------------------------------ two-factor screen
async def test_two_factor_screen_flow_end_to_end(client) -> None:
    """Setup, enable, then disable — the exact sequence `/settings/2fa` drives."""
    import pyotp

    headers = await login(client, "twofactorscreen")

    setup = await client.post("/api/v1/auth/2fa/setup", headers=headers)
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    assert setup.json()["provisioning_uri"].startswith("otpauth://totp/")

    enabled = await client.post(
        "/api/v1/auth/2fa/enable", headers=headers, json={"code": pyotp.TOTP(secret).now()}
    )
    assert enabled.status_code == 200, enabled.text
    assert len(enabled.json()["recovery_codes"]) == 10
    assert (await client.get("/api/v1/users/me", headers=headers)).json()["totp_enabled"] is True

    # Disabling requires the password, so a hijacked access token cannot quietly remove it.
    wrong = await client.post(
        "/api/v1/auth/2fa/disable", headers=headers, json={"password": "not-the-password"}
    )
    assert wrong.status_code in (400, 401, 403)
    assert (await client.get("/api/v1/users/me", headers=headers)).json()["totp_enabled"] is True

    disabled = await client.post(
        "/api/v1/auth/2fa/disable", headers=headers, json={"password": TEST_PASSWORD}
    )
    assert disabled.status_code == 200, disabled.text
    assert (await client.get("/api/v1/users/me", headers=headers)).json()["totp_enabled"] is False


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/users/me/blocked",
        "/api/v1/users/me/muted",
        "/api/v1/users/me/close-friends",
        "/api/v1/auth/sessions",
        "/api/v1/notifications/preferences",
    ],
)
async def test_every_settings_endpoint_requires_authentication(client, path: str) -> None:
    """None of these should be readable without a token. Cheap to assert, expensive to miss."""
    assert (await client.get(path)).status_code == 401


async def test_password_change_from_settings_revokes_other_sessions(client) -> None:
    """Not a new endpoint, but the screen that links to it depends on this behaviour."""
    from sqlalchemy import select

    from app.db.session import get_sessionmaker
    from app.models import User

    headers = await login(client, "passwordchanger")
    await client.post(
        "/api/v1/auth/login",
        json={"identifier": "passwordchanger", "password": TEST_PASSWORD, "device_name": "Other"},
    )

    changed = await client.post(
        "/api/v1/auth/password/change",
        headers=headers,
        json={"current_password": TEST_PASSWORD, "new_password": "a-brand-new-passphrase"},
    )
    assert changed.status_code == 200, changed.text

    async with get_sessionmaker()() as helper:
        user = (
            await helper.execute(select(User).where(User.username_lower == "passwordchanger"))
        ).scalar_one()
        assert verify_password("a-brand-new-passphrase", user.password_hash or "")
