from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Payment, Plan, Subscription, User

STATUS_NAMES = {'pending': 'در انتظار بررسی', 'approved': 'تأییدشده', 'rejected': 'ردشده'}


def active_subscription(session, user_id, now=None):
    """Latest covering subscription, or None when the user has no active period."""
    now = now or datetime.now(timezone.utc)
    return session.scalar(select(Subscription).where(Subscription.user_id == user_id, Subscription.starts_at <= now, Subscription.ends_at > now).order_by(Subscription.ends_at.desc(), Subscription.id.desc()).limit(1))


def subscription_state(session, user_id, now=None):
    """User-visible status with the plan name and the Tehran subscription window."""
    from .service import TEHRAN

    now = now or datetime.now(timezone.utc)
    current = active_subscription(session, user_id, now)
    pending = session.scalar(select(Payment).where(Payment.user_id == user_id, Payment.status == 'pending').order_by(Payment.id.desc()).limit(1))
    state = {'step': 'subscription', 'active': current is not None, 'pending_payment_id': pending.id if pending else None}
    if current is not None:
        plan = session.get(Plan, current.plan_id)
        state.update(plan_name=plan.name if plan else f'طرح {current.plan_id}', starts_local=current.starts_at.astimezone(TEHRAN).strftime('%Y/%m/%d %H:%M'), ends_local=current.ends_at.astimezone(TEHRAN).strftime('%Y/%m/%d %H:%M'))
    if pending is not None:
        plan = session.get(Plan, pending.plan_id)
        state.update(pending_plan_name=plan.name if plan else f'طرح {pending.plan_id}', pending_status=STATUS_NAMES['pending'])
    return state


def available_plans(session):
    return session.scalars(select(Plan).where(Plan.active.is_(True)).order_by(Plan.id)).all()


def submit_payment(session, user_id, plan_id, receipt_text, now=None):
    """Record one manual card-to-card receipt; one pending payment per user and plan.

    The receipt is the user's own transfer note (last digits, time or tracking
    number); verification stays manual and happens in the admin decision below.
    """
    now = now or datetime.now(timezone.utc)
    if session.get(User, user_id) is None or not isinstance(receipt_text, str) or not 0 < len(receipt_text.strip()) <= 500:
        return None
    plan = session.get(Plan, plan_id)
    if plan is None or not plan.active:
        return None
    if session.scalar(select(Payment).where(Payment.user_id == user_id, Payment.plan_id == plan_id, Payment.status == 'pending')):
        return None
    payment = Payment(user_id=user_id, plan_id=plan_id, status='pending', receipt_text=receipt_text.strip(), created_at=now)
    session.add(payment)
    session.flush()
    return payment


def user_payments(session, user_id):
    return session.scalars(select(Payment).where(Payment.user_id == user_id).order_by(Payment.id.desc())).all()


def decide_payment(session, payment_id, admin_id, approve, now=None):
    """Approve or reject a pending payment; approval extends the subscription window."""
    now = now or datetime.now(timezone.utc)
    payment = session.scalar(select(Payment).where(Payment.id == payment_id, Payment.status == 'pending').with_for_update())
    if payment is None:
        return None
    plan = session.get(Plan, payment.plan_id)
    if plan is None:
        return None
    payment.status = 'approved' if approve else 'rejected'
    payment.decided_by = admin_id
    payment.decided_at = now
    subscription = None
    if approve:
        latest = session.scalar(select(Subscription).where(Subscription.user_id == payment.user_id).order_by(Subscription.ends_at.desc(), Subscription.id.desc()).limit(1))
        if latest is not None and latest.ends_at.tzinfo is None:
            latest.ends_at = latest.ends_at.replace(tzinfo=timezone.utc)
        if latest is not None and latest.starts_at.tzinfo is None:
            latest.starts_at = latest.starts_at.replace(tzinfo=timezone.utc)
        start = max(now, latest.ends_at) if latest else now
        subscription = Subscription(user_id=payment.user_id, plan_id=plan.id, starts_at=start, ends_at=start + timedelta(days=plan.duration_days))
        session.add(subscription)
    session.flush()
    return payment, subscription
