"""Broadcast jobs: a durable queue in the database, worked by a separate process.

A broadcast is queued with one pending delivery per user; the worker claims the
oldest queued broadcast, sends the deliveries in batches and records the result
of each recipient, so progress, failures and their reasons stay readable.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Broadcast, BroadcastDelivery, User

STATUS_NAMES = {'queued': 'در صف', 'sending': 'در حال ارسال', 'done': 'پایان‌یافته', 'cancelled': 'لغوشده'}
DELIVERY_NAMES = {'pending': 'در انتظار', 'sent': 'ارسال‌شده', 'failed': 'خطا'}
ERROR_LIMIT = 300


def create_broadcast(session, admin_id, text, now=None):
    """Queue one message for every stored user with one pending delivery each."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not 1 <= len(text) <= 4096 or session.get(User, admin_id) is None:
        return None
    user_ids = session.scalars(select(User.id).order_by(User.id)).all()
    if not user_ids:
        return None
    broadcast = Broadcast(admin_id=admin_id, text=text, status='queued', total=len(user_ids), created_at=now)
    session.add(broadcast)
    session.flush()
    session.add_all(BroadcastDelivery(broadcast_id=broadcast.id, user_id=user_id) for user_id in user_ids)
    session.flush()
    from .jobs import enqueue

    enqueue(session, 'broadcast', broadcast.id, now)
    return broadcast


def claim_broadcast(session, now=None):
    """Take the oldest queued broadcast; PostgreSQL skips rows another worker holds."""
    now = now or datetime.now(timezone.utc)
    query = select(Broadcast).where(Broadcast.status == 'queued').order_by(Broadcast.id).limit(1)
    if session.get_bind().dialect.name == 'postgresql':
        query = query.with_for_update(skip_locked=True)
    broadcast = session.scalar(query)
    if broadcast is None:
        return None
    broadcast.status = 'sending'
    broadcast.started_at = now
    session.flush()
    return broadcast.id


def claim_broadcast_by_id(session, broadcast_id, now=None):
    """Claim one queued broadcast named by a job, or None when it is no longer queued."""
    now = now or datetime.now(timezone.utc)
    query = select(Broadcast).where(Broadcast.id == broadcast_id, Broadcast.status == 'queued')
    if session.get_bind().dialect.name == 'postgresql':
        query = query.with_for_update(skip_locked=True)
    broadcast = session.scalar(query)
    if broadcast is None:
        return None
    broadcast.status = 'sending'
    broadcast.started_at = now
    session.flush()
    return broadcast.id


def release_sending(session, now=None, after_minutes=15):
    """Return broadcasts whose worker died mid-send to the queue, so they resume."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=after_minutes)
    stuck = session.scalars(select(Broadcast).where(Broadcast.status == 'sending', Broadcast.started_at.is_not(None), Broadcast.started_at <= cutoff)).all()
    for broadcast in stuck:
        broadcast.status = 'queued'
        broadcast.started_at = None
    session.flush()
    return len(stuck)


def next_deliveries(session, broadcast_id, limit=20):
    rows = session.scalars(select(BroadcastDelivery).where(BroadcastDelivery.broadcast_id == broadcast_id, BroadcastDelivery.status == 'pending').order_by(BroadcastDelivery.id).limit(limit)).all()
    return [{'id': row.id, 'user_id': row.user_id} for row in rows]


def mark_delivery(session, delivery_id, ok, error=None, now=None):
    """Record one recipient result and move the broadcast counters."""
    now = now or datetime.now(timezone.utc)
    delivery = session.scalar(select(BroadcastDelivery).where(BroadcastDelivery.id == delivery_id, BroadcastDelivery.status == 'pending'))
    if delivery is None:
        return None
    delivery.status = 'sent' if ok else 'failed'
    delivery.error = None if ok else (str(error) if error else 'خطای نامشخص')[:ERROR_LIMIT]
    delivery.sent_at = now
    broadcast = session.get(Broadcast, delivery.broadcast_id)
    if broadcast is not None:
        if ok:
            broadcast.sent += 1
        else:
            broadcast.failed += 1
    session.flush()
    return delivery.status


def finish_broadcast_if_done(session, broadcast_id, now=None):
    """Close a sending broadcast only when no pending delivery is left."""
    now = now or datetime.now(timezone.utc)
    remaining = session.scalar(select(func.count(BroadcastDelivery.id)).where(BroadcastDelivery.broadcast_id == broadcast_id, BroadcastDelivery.status == 'pending'))
    broadcast = session.get(Broadcast, broadcast_id)
    if remaining or broadcast is None or broadcast.status != 'sending':
        return False
    broadcast.status = 'done'
    broadcast.finished_at = now
    session.flush()
    return True


def cancel_broadcast(session, broadcast_id, now=None):
    """Only a queued broadcast can be cancelled; a worker-claimed one is not."""
    now = now or datetime.now(timezone.utc)
    broadcast = session.get(Broadcast, broadcast_id)
    if broadcast is None or broadcast.status != 'queued':
        return False
    broadcast.status = 'cancelled'
    broadcast.finished_at = now
    session.flush()
    return True


def broadcast_progress(session, broadcast_id):
    broadcast = session.get(Broadcast, broadcast_id)
    if broadcast is None:
        return None
    counts = dict(session.execute(select(BroadcastDelivery.status, func.count(BroadcastDelivery.id)).where(BroadcastDelivery.broadcast_id == broadcast_id).group_by(BroadcastDelivery.status)).all())
    return {'id': broadcast.id, 'status': broadcast.status, 'status_name': STATUS_NAMES[broadcast.status], 'text': broadcast.text, 'total': broadcast.total, 'sent': broadcast.sent, 'failed': broadcast.failed, 'pending': counts.get('pending', 0), 'created_at': broadcast.created_at, 'started_at': broadcast.started_at, 'finished_at': broadcast.finished_at}


def broadcasts_list(session, limit=10):
    return [broadcast_progress(session, broadcast.id) for broadcast in session.scalars(select(Broadcast).order_by(Broadcast.id.desc()).limit(limit)).all()]


def broadcast_detail(session, broadcast_id, limit=10):
    progress = broadcast_progress(session, broadcast_id)
    if progress is None:
        return None
    deliveries = session.scalars(select(BroadcastDelivery).where(BroadcastDelivery.broadcast_id == broadcast_id, BroadcastDelivery.status != 'pending').order_by(BroadcastDelivery.id.desc()).limit(limit)).all()
    progress['deliveries'] = [{'user_id': row.user_id, 'status_name': DELIVERY_NAMES[row.status], 'error': row.error} for row in deliveries]
    return progress
