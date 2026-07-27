"""v1 API router aggregation.

Route ordering matters here. FastAPI matches in registration order, so literal paths must be
registered before the parameterised paths that would otherwise swallow them —
``/chats/folders`` has to win over ``/chats/{chat_id}``. The routers are ordered accordingly, and
within ``chats.py`` the literal routes are declared first.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import auth, chats, feed, media, posts, users
from app.api.v1.system import (
    admin_router,
    bots_router,
    calls_router,
    insights_router,
    moderation_router,
    notifications_router,
    payments_router,
)

api_router = APIRouter()

api_router.include_router(auth.router)
api_router.include_router(media.router)
api_router.include_router(users.router)
api_router.include_router(feed.router)
api_router.include_router(posts.router)
api_router.include_router(chats.router)
api_router.include_router(notifications_router)
api_router.include_router(calls_router)
api_router.include_router(moderation_router)
api_router.include_router(admin_router)
api_router.include_router(payments_router)
api_router.include_router(bots_router)
api_router.include_router(insights_router)

__all__ = ["api_router"]
