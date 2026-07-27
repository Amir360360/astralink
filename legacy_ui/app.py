"""legacy_ui — a zero-build fallback interface.

Server-rendered Jinja2 with HTMX for interactivity. No Node, no bundler, no build step:
``uvicorn legacy_ui.app:app`` and it works.

It exists for three real reasons rather than as a curiosity:

* **Smoke testing.** It exercises the API the way a browser does — cookies, forms,
  redirects — which catches a class of bug that a JSON test client never will.
* **Constrained clients.** Embedded browsers, very old devices, and text-mode browsers
  get a usable interface.
* **Debugging.** When something looks wrong in the React app, rendering the same data
  through a dumb template tells you immediately whether the problem is the API or the
  client.

It talks to the backend over HTTP like any other client — it does not import the ORM.
That constraint is deliberate: it keeps the API honest about being self-sufficient.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pathlib import Path

API_BASE = os.environ.get("ASTRA_API_BASE", "http://localhost:8000/api/v1")
BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(
    title="AstraSocial · legacy UI",
    docs_url=None,
    redoc_url=None,
    description="Server-rendered fallback interface. See legacy_ui/app.py for why it exists.",
)
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# Persian needs to render right-to-left here too; the templates read this from the locale.
templates.env.globals["rtl_locales"] = {"fa"}


async def call_api(
    request: Request,
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    """Proxy a call to the API, forwarding the session cookie as a bearer token.

    The token lives in an HttpOnly cookie set at login, so JavaScript cannot read it —
    which is the whole point of this flow existing.
    """
    token = request.cookies.get("legacy_token")
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.request(
            method, f"{API_BASE}{path}", json=json, params=params, headers=headers
        )
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def render(request: Request, template: str, **context: Any) -> HTMLResponse:
    locale = request.cookies.get("legacy_locale", "en")
    return templates.TemplateResponse(
        request=request,
        name=template,
        context={"locale": locale, "rtl": locale == "fa", **context},
    )


# ------------------------------------------------------------------ auth
@app.get("/login", response_class=HTMLResponse)
async def login_form(request: Request) -> HTMLResponse:
    return render(request, "login.html", error=None)


@app.post("/login")
async def login_submit(
    request: Request,
    identifier: str = Form(...),
    password: str = Form(...),
) -> Response:
    status, body = await call_api(
        request, "POST", "/auth/login", json={"identifier": identifier, "password": password}
    )
    if status != 200 or not body:
        message = (body or {}).get("error", {}).get("message", "Sign-in failed")
        return render(request, "login.html", error=message)

    if body.get("mfa_required"):
        response = render(request, "mfa.html", mfa_token=body["mfa_token"], error=None)
        return response

    tokens = body["tokens"]
    response = RedirectResponse("/", status_code=303)
    _set_session_cookies(response, tokens)
    return response


@app.post("/login/mfa")
async def login_mfa(
    request: Request, mfa_token: str = Form(...), code: str = Form(...)
) -> Response:
    status, body = await call_api(
        request, "POST", "/auth/login/mfa", json={"mfa_token": mfa_token, "code": code}
    )
    if status != 200 or not body or not body.get("tokens"):
        message = (body or {}).get("error", {}).get("message", "Invalid code")
        return render(request, "mfa.html", mfa_token=mfa_token, error=message)

    response = RedirectResponse("/", status_code=303)
    _set_session_cookies(response, body["tokens"])
    return response


def _set_session_cookies(response: Response, tokens: dict[str, Any]) -> None:
    """HttpOnly + SameSite=Lax: not readable by script, not sent on cross-site POSTs."""
    response.set_cookie(
        "legacy_token",
        tokens["access_token"],
        httponly=True,
        samesite="lax",
        max_age=tokens.get("expires_in", 900),
        path="/",
    )
    response.set_cookie(
        "legacy_refresh",
        tokens["refresh_token"],
        httponly=True,
        samesite="lax",
        max_age=30 * 86400,
        path="/",
    )


@app.post("/logout")
async def logout(request: Request) -> Response:
    await call_api(request, "POST", "/auth/logout")
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie("legacy_token", path="/")
    response.delete_cookie("legacy_refresh", path="/")
    return response


@app.post("/locale")
async def set_locale(request: Request, locale: str = Form(...)) -> Response:
    response = RedirectResponse(request.headers.get("referer", "/"), status_code=303)
    response.set_cookie("legacy_locale", "fa" if locale == "fa" else "en", max_age=31536000, path="/")
    return response


# ------------------------------------------------------------------ feed
@app.get("/", response_class=HTMLResponse)
async def home(request: Request) -> Response:
    if "legacy_token" not in request.cookies:
        return RedirectResponse("/login", status_code=303)

    status, me = await call_api(request, "GET", "/users/me")
    if status == 401:
        return RedirectResponse("/login", status_code=303)

    _, feed = await call_api(request, "GET", "/feed", params={"limit": 10})
    _, tray = await call_api(request, "GET", "/stories/tray")

    return render(
        request,
        "feed.html",
        me=me,
        posts=(feed or {}).get("items", []),
        next_cursor=(feed or {}).get("next_cursor"),
        stories=tray or [],
    )


@app.get("/feed/page", response_class=HTMLResponse)
async def feed_page(request: Request, cursor: str | None = None) -> HTMLResponse:
    """HTMX endpoint: returns only the post fragments, appended to the list.

    Infinite scroll without a single line of hand-written JavaScript — the HTMX
    attributes in the template do the work.
    """
    _, feed = await call_api(request, "GET", "/feed", params={"limit": 10, "cursor": cursor})
    return render(
        request,
        "_posts.html",
        posts=(feed or {}).get("items", []),
        next_cursor=(feed or {}).get("next_cursor"),
    )


@app.post("/posts/{post_id}/like", response_class=HTMLResponse)
async def toggle_like(request: Request, post_id: str, liked: str = Form("false")) -> HTMLResponse:
    """Returns just the replacement button, which HTMX swaps in place."""
    already = liked == "true"
    method = "DELETE" if already else "POST"
    _, body = await call_api(request, method, f"/likes/post/{post_id}")
    return render(
        request,
        "_like_button.html",
        post_id=post_id,
        liked=not already,
        like_count=(body or {}).get("like_count", 0),
    )


# ------------------------------------------------------------------ chats
@app.get("/chats", response_class=HTMLResponse)
async def chat_list(request: Request) -> Response:
    if "legacy_token" not in request.cookies:
        return RedirectResponse("/login", status_code=303)
    _, me = await call_api(request, "GET", "/users/me")
    _, chats = await call_api(request, "GET", "/chats", params={"limit": 40})
    return render(request, "chats.html", me=me, chats=(chats or {}).get("items", []))


@app.get("/chats/{chat_id}", response_class=HTMLResponse)
async def chat_room(request: Request, chat_id: str) -> Response:
    if "legacy_token" not in request.cookies:
        return RedirectResponse("/login", status_code=303)

    _, me = await call_api(request, "GET", "/users/me")
    _, chat = await call_api(request, "GET", f"/chats/{chat_id}")
    _, messages = await call_api(
        request, "GET", f"/chats/{chat_id}/messages", params={"limit": 40}
    )

    # The API returns newest-first; templates read oldest-first.
    items = list(reversed((messages or {}).get("items", [])))
    return render(request, "chat_room.html", me=me, chat=chat, messages=items)


@app.get("/chats/{chat_id}/messages", response_class=HTMLResponse)
async def chat_messages_fragment(request: Request, chat_id: str) -> HTMLResponse:
    """Polled by HTMX every few seconds.

    Polling rather than a socket is the honest trade for a no-JavaScript client: it costs
    a request every 4 seconds and is a few seconds behind, which is a reasonable price for
    needing no client runtime at all.
    """
    _, me = await call_api(request, "GET", "/users/me")
    _, messages = await call_api(
        request, "GET", f"/chats/{chat_id}/messages", params={"limit": 40}
    )
    items = list(reversed((messages or {}).get("items", [])))
    return render(request, "_messages.html", me=me, messages=items)


@app.post("/chats/{chat_id}/send", response_class=HTMLResponse)
async def send_message(request: Request, chat_id: str, text: str = Form(...)) -> HTMLResponse:
    await call_api(request, "POST", f"/chats/{chat_id}/messages", json={"text": text})
    return await chat_messages_fragment(request, chat_id)


# ------------------------------------------------------------------ profile
@app.get("/u/{username}", response_class=HTMLResponse)
async def profile(request: Request, username: str) -> Response:
    _, me = await call_api(request, "GET", "/users/me")
    status, user = await call_api(request, "GET", f"/users/{username}")
    if status == 404:
        return render(request, "not_found.html", me=me)
    _, posts = await call_api(request, "GET", f"/users/{username}/posts", params={"limit": 24})
    return render(
        request, "profile.html", me=me, user=user, posts=(posts or {}).get("items", [])
    )


@app.get("/notifications", response_class=HTMLResponse)
async def notifications(request: Request) -> Response:
    if "legacy_token" not in request.cookies:
        return RedirectResponse("/login", status_code=303)
    _, me = await call_api(request, "GET", "/users/me")
    _, items = await call_api(request, "GET", "/notifications", params={"limit": 30})
    return render(request, "notifications.html", me=me, items=(items or {}).get("items", []))


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "ui": "legacy"}
