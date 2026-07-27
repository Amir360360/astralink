"""Celery application and schedule.

Queue routing is deliberate: media transcoding is CPU-bound and can occupy a worker for minutes,
so it gets its own queue and its own worker pool. Mixing it with notification delivery would mean
a 4K video upload delays everyone's push notifications.

Tasks that touch the database open their own short-lived async session inside ``asyncio.run``.
Celery workers are synchronous processes, so there is no ambient event loop to reuse — and
sharing an engine across forked processes is how you get "connection already closed" in
production.
"""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.config import settings

celery_app = Celery(
    "astrasocial",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=1800,
    task_soft_time_limit=1500,
    task_acks_late=True,
    # A worker that crashes mid-task should not have hoarded 40 more.
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=200,  # bounds any slow leak in FFmpeg wrappers
    result_expires=3600,
    broker_connection_retry_on_startup=True,
    task_default_queue="default",
    task_routes={
        "app.workers.tasks.process_media_task": {"queue": "media"},
        "app.workers.tasks.build_data_export": {"queue": "media"},
        "app.workers.tasks.fanout_post_task": {"queue": "fanout"},
        "app.workers.tasks.deliver_announcement": {"queue": "fanout"},
        "app.workers.tasks.notify_story_followers": {"queue": "fanout"},
    },
    beat_schedule={
        "publish-scheduled-posts": {
            "task": "app.workers.tasks.publish_scheduled_posts",
            "schedule": 60.0,
        },
        "publish-scheduled-messages": {
            "task": "app.workers.tasks.publish_scheduled_messages",
            "schedule": 30.0,
        },
        "purge-expired-stories": {
            "task": "app.workers.tasks.purge_expired_stories",
            "schedule": crontab(minute="*/15"),
        },
        "purge-self-destruct-messages": {
            "task": "app.workers.tasks.purge_self_destruct_messages",
            "schedule": 60.0,
        },
        "expire-ringing-calls": {
            "task": "app.workers.tasks.expire_ringing_calls",
            "schedule": 30.0,
        },
        "refresh-trend-scores": {
            "task": "app.workers.tasks.refresh_trends",
            "schedule": crontab(minute="*/5"),
        },
        "flush-counters": {
            "task": "app.workers.tasks.flush_counters",
            "schedule": 60.0,
        },
        "trim-timelines": {
            "task": "app.workers.tasks.trim_feed_entries",
            "schedule": crontab(hour="4", minute="0"),
        },
        "reconcile-counters": {
            "task": "app.workers.tasks.reconcile_counter_slice",
            "schedule": crontab(hour="3", minute="30"),
        },
        "prune-bot-updates": {
            "task": "app.workers.tasks.prune_bot_updates",
            "schedule": crontab(hour="*/6", minute="10"),
        },
        "finalise-deletions": {
            "task": "app.workers.tasks.finalise_account_deletions",
            "schedule": crontab(hour="2", minute="0"),
        },
        "expire-sessions": {
            "task": "app.workers.tasks.prune_expired_sessions",
            "schedule": crontab(hour="*/12", minute="20"),
        },
    },
)

__all__ = ["celery_app"]
