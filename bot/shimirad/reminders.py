"""Daily practice reminders.

Each user keeps one reminder setting (enabled, Tehran hour and minute). The bot
turns enabled settings into one reminder job per user and Tehran day, and the
same worker that sends broadcasts picks due jobs up, sends them and records the
outcome of every user, so a failure keeps its reason and a restart loses nothing.
"""
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import ReminderConfig, ReminderJob, User
from .service import TEHRAN

ERROR_LIMIT = 300
STUCK_SECONDS = 600
DEFAULT_HOUR = 20
DEFAULT_MINUTE = 0
REMINDER_TEXT = 'وقت تمرین شیمی است. با /start یک آزمون تازه را شروع کنید.'


def local_now(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(TEHRAN)


def reminder_time(hour, minute):
    return f'{int(hour):02d}:{int(minute):02d}'


def valid_time(hour, minute):
    return isinstance(hour, int) and isinstance(minute, int) and 0 <= hour <= 23 and 0 <= minute <= 59 and not isinstance(hour, bool) and not isinstance(minute, bool)


def set_reminder(session, user_id, enabled, hour, minute, now=None):
    """Turn the reminder on or off, keeping the chosen Tehran time; returns the setting."""
    now = now or datetime.now(timezone.utc)
    if session.get(User, user_id) is None or not valid_time(hour, minute):
        return None
    row = session.get(ReminderConfig, user_id)
    if row is None:
        row = ReminderConfig(user_id=user_id, enabled=bool(enabled), hour=hour, minute=minute, updated_at=now)
        session.add(row)
    else:
        row.enabled = bool(enabled)
        row.hour = hour
        row.minute = minute
        row.updated_at = now
    session.flush()
    return row


def reminder_state(session, user_id):
    row = session.get(ReminderConfig, user_id)
    if row is None:
        return {'step': 'reminder', 'enabled': False, 'hour': DEFAULT_HOUR, 'minute': DEFAULT_MINUTE, 'time': reminder_time(DEFAULT_HOUR, DEFAULT_MINUTE)}
    return {'step': 'reminder', 'enabled': row.enabled, 'hour': row.hour, 'minute': row.minute, 'time': reminder_time(row.hour, row.minute)}


def schedule_time(hour, minute, tehran_date):
    """UTC instant of a Tehran wall-clock time on one Tehran day."""
    return datetime.combine(tehran_date, time(hour, minute), tzinfo=TEHRAN).astimezone(timezone.utc)


def enqueue_due(session, now=None):
    """Create today's pending job for every enabled reminder whose Tehran time has come.

    The unique (user, Tehran day) constraint keeps a second run from adding a
    duplicate, and it also remembers that a day was already handled.
    """
    now = now or datetime.now(timezone.utc)
    local = local_now(now)
    today = local.date()
    created = []
    rows = session.scalars(select(ReminderConfig).where(ReminderConfig.enabled.is_(True))).all()
    for config in rows:
        scheduled = schedule_time(config.hour, config.minute, today)
        if scheduled > now:
            continue
        existing = session.scalar(select(ReminderJob).where(ReminderJob.user_id == config.user_id, ReminderJob.tehran_date == today))
        if existing is not None:
            continue
        job = ReminderJob(user_id=config.user_id, tehran_date=today, scheduled_at=scheduled, status='pending', created_at=now)
        session.add(job)
        created.append(job)
    session.flush()
    return created


def claim_reminder(session, now=None):
    """Take the oldest due pending job; a restart leaves earlier ones pending again."""
    now = now or datetime.now(timezone.utc)
    query = select(ReminderJob).where(ReminderJob.status == 'pending', ReminderJob.scheduled_at <= now).order_by(ReminderJob.id).limit(1)
    if session.get_bind().dialect.name == 'postgresql':
        query = query.with_for_update(skip_locked=True)
    job = session.scalar(query)
    if job is None:
        return None
    job.status = 'sending'
    job.claimed_at = now
    session.flush()
    return {'id': job.id, 'user_id': job.user_id}


def release_stuck(session, now=None, after_seconds=STUCK_SECONDS):
    """Return jobs a killed worker left in `sending` to the queue so they are retried."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=after_seconds)
    stuck = session.scalars(select(ReminderJob).where(ReminderJob.status == 'sending', ReminderJob.claimed_at.is_not(None), ReminderJob.claimed_at <= cutoff)).all()
    for job in stuck:
        job.status = 'pending'
        job.claimed_at = None
    session.flush()
    return len(stuck)


def finish_reminder(session, job_id, ok, error=None, now=None):
    """Record the outcome of one reminder; a failure keeps its reason."""
    now = now or datetime.now(timezone.utc)
    job = session.scalar(select(ReminderJob).where(ReminderJob.id == job_id, ReminderJob.status == 'sending'))
    if job is None:
        return None
    job.status = 'sent' if ok else 'failed'
    job.error = None if ok else (str(error) or 'خطای نامشخص')[:ERROR_LIMIT]
    job.sent_at = now
    session.flush()
    return job.status


def reminder_summary(session, now=None):
    """Counts for the admin panel: enabled reminders and sent or failed jobs today."""
    now = now or datetime.now(timezone.utc)
    today = local_now(now).date()
    enabled = session.scalar(select(func.count(ReminderConfig.user_id)).where(ReminderConfig.enabled.is_(True))) or 0
    counts = dict(session.execute(select(ReminderJob.status, func.count(ReminderJob.id)).where(ReminderJob.tehran_date == today).group_by(ReminderJob.status)).all())
    return {'step': 'reminder_panel', 'enabled': enabled, 'pending': counts.get('pending', 0) + counts.get('sending', 0), 'sent': counts.get('sent', 0), 'failed': counts.get('failed', 0)}


def next_enabled_date(hour, minute, now=None):
    """First Tehran day whose reminder time is still ahead, for the confirmation text."""
    local = local_now(now)
    if schedule_time(hour, minute, local.date()) > local:
        return local.date()
    return (local + timedelta(days=1)).date()


def reminder_confirmation(state, now=None):
    """Sentence shown after a change: on, the Tehran time and the next send day."""
    if not state['enabled']:
        return f"یادآوری خاموش شد. ساعت ذخیره‌شده {state['time']} به وقت تهران است."
    day = next_enabled_date(state['hour'], state['minute'], now)
    return f"یادآوری روشن شد: هر روز ساعت {state['time']} به وقت تهران؛ نخستین ارسال {day.isoformat()}."
