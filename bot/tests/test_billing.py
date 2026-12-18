"""Plans, manual payments and subscriptions."""
import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from shimirad.billing import active_subscription, available_plans, decide_payment, submit_payment, subscription_state, user_payments
from shimirad.models import Base, Payment, Plan, Subscription, User


@pytest.fixture
def engine():
    url = os.getenv('TEST_DATABASE_URL') or 'sqlite://'
    engine = create_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


def seed(session):
    session.add(User(id=61, name='N', grade=10, avatar='x'))
    session.add(Plan(id=1, name='ماهانه', duration_days=30, price_toman=100000, active=True))
    session.add(Plan(id=2, name='غیرفعال', duration_days=30, price_toman=1, active=False))


def test_submit_approve_and_extend(engine):
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    with Session(engine) as session, session.begin():
        seed(session)
    with Session(engine) as session, session.begin():
        assert submit_payment(session, 61, 2, 'receipt') is None
        assert submit_payment(session, 61, 1, '') is None
        assert submit_payment(session, 61, 1, 'x' * 501) is None
        payment_id = submit_payment(session, 61, 1, '  رسید ۱۲۳۴  ', now=now).id
    with Session(engine) as session:
        payment = session.get(Payment, payment_id)
        assert payment.receipt_text == 'رسید ۱۲۳۴' and payment.status == 'pending'
    with Session(engine) as session, session.begin():
        assert submit_payment(session, 61, 1, 'again') is None
    with Session(engine) as session:
        assert subscription_state(session, 61, now=now)['pending_payment_id'] == payment_id
    with Session(engine) as session, session.begin():
        approved, subscription = decide_payment(session, payment_id, admin_id=7, approve=True, now=now)
        assert (approved.status, approved.decided_by) == ('approved', 7)
        assert subscription.ends_at - subscription.starts_at == timedelta(days=30)
    with Session(engine) as session:
        assert active_subscription(session, 61, now=now + timedelta(days=10)).plan_id == 1
        state = subscription_state(session, 61, now=now + timedelta(days=10))
        assert state['active'] and state['plan_name'] == 'ماهانه'
    with Session(engine) as session, session.begin():
        second = submit_payment(session, 61, 1, 'second receipt', now=now + timedelta(days=10)).id
        decide_payment(session, second, admin_id=7, approve=True, now=now + timedelta(days=10))
    with Session(engine) as session:
        latest = session.scalar(select(Subscription).where(Subscription.user_id == 61).order_by(Subscription.ends_at.desc()).limit(1))
        assert latest.ends_at.replace(tzinfo=timezone.utc) == now + timedelta(days=60)
    with Session(engine) as session:
        assert len(user_payments(session, 61)) == 2
        assert available_plans(session) == [session.get(Plan, 1)]


def test_reject_leaves_no_subscription(engine):
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    with Session(engine) as session, session.begin():
        seed(session)
        payment_id = submit_payment(session, 61, 1, 'receipt', now=now).id
    with Session(engine) as session, session.begin():
        rejected, subscription = decide_payment(session, payment_id, admin_id=7, approve=False, now=now)
        assert (rejected.status, subscription) == ('rejected', None)
        assert decide_payment(session, payment_id, admin_id=7, approve=True) is None
    with Session(engine) as session:
        assert active_subscription(session, 61, now=now) is None
        assert subscription_state(session, 61, now=now)['active'] is False
        assert session.scalar(select(Payment)).decided_at is not None
