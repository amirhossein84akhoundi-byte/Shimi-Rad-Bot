"""Broadcast queue and worker tests; PostgreSQL when TEST_DATABASE_URL is set."""
import asyncio
import os

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from shimirad.broadcast import broadcast_detail, broadcast_progress, broadcasts_list, cancel_broadcast, claim_broadcast, create_broadcast, finish_broadcast_if_done, mark_delivery, next_deliveries
from shimirad.models import Base, Broadcast, User
from shimirad.worker import deliver_broadcast, describe_error


@pytest.fixture
def engine():
    url = os.getenv('TEST_DATABASE_URL') or 'sqlite://'
    engine = create_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


def seed(engine, total=3):
    with Session(engine) as session, session.begin():
        session.add(User(id=99, name='A', grade=10, avatar='x'))
        session.add_all(User(id=number, name=f'U{number}', grade=10, avatar='x') for number in range(1, total + 1))


def queue(engine, text='متن', total=3):
    seed(engine, total)
    with Session(engine) as session, session.begin():
        return create_broadcast(session, 99, text).id


def test_queue_fills_one_delivery_per_user_and_claims_once(engine):
    broadcast_id = queue(engine, '  پیام آزمون  ')
    with Session(engine) as session:
        progress = broadcast_progress(session, broadcast_id)
        assert (progress['status_name'], progress['total'], progress['pending'], progress['sent'], progress['failed']) == ('در صف', 4, 4, 0, 0)
        assert progress['text'] == 'پیام آزمون'
    with Session(engine) as session, session.begin():
        assert claim_broadcast(session) == broadcast_id
    with Session(engine) as session, session.begin():
        assert claim_broadcast(session) is None
    with Session(engine) as session:
        assert broadcast_detail(session, broadcast_id)['status_name'] == 'در حال ارسال'


def test_deliveries_record_results_and_close_the_broadcast(engine):
    broadcast_id = queue(engine, total=1)
    with Session(engine) as session, session.begin():
        assert claim_broadcast(session) == broadcast_id
    with Session(engine) as session:
        assert [delivery['user_id'] for delivery in next_deliveries(session, broadcast_id, limit=1)] == [1]
    with Session(engine) as session, session.begin():
        first = next_deliveries(session, broadcast_id, limit=1)[0]
        assert mark_delivery(session, first['id'], True) == 'sent'
        assert mark_delivery(session, first['id'], False, 'دوباره') is None
        assert finish_broadcast_if_done(session, broadcast_id) is False
        second = next_deliveries(session, broadcast_id, limit=1)[0]
        assert second['user_id'] == 99
        assert mark_delivery(session, second['id'], False, 'کاربر ربات را بلاک کرده است') == 'failed'
        assert finish_broadcast_if_done(session, broadcast_id) is True
    with Session(engine) as session:
        progress = broadcast_progress(session, broadcast_id)
        assert (progress['status_name'], progress['sent'], progress['failed'], progress['pending']) == ('پایان‌یافته', 1, 1, 0)
        detail = broadcast_detail(session, broadcast_id)
        assert [(delivery['user_id'], delivery['status_name'], delivery['error']) for delivery in detail['deliveries']] == [(99, 'خطا', 'کاربر ربات را بلاک کرده است'), (1, 'ارسال‌شده', None)]
    with Session(engine) as session, session.begin():
        assert finish_broadcast_if_done(session, broadcast_id) is False


def test_cancel_only_reaches_a_queued_broadcast(engine):
    broadcast_id = queue(engine)
    with Session(engine) as session, session.begin():
        assert cancel_broadcast(session, broadcast_id) is True
        assert cancel_broadcast(session, broadcast_id) is False
    with Session(engine) as session, session.begin():
        assert claim_broadcast(session) is None
    with Session(engine) as session:
        assert broadcast_progress(session, broadcast_id)['status_name'] == 'لغوشده'
        assert broadcasts_list(session)[0]['id'] == broadcast_id


def test_invalid_text_and_empty_audience_are_refused(engine):
    with Session(engine) as session, session.begin():
        session.add(User(id=99, name='A', grade=10, avatar='x'))
    with Session(engine) as session, session.begin():
        assert create_broadcast(session, 99, '   ') is None
        assert create_broadcast(session, 99, 'x' * 5000) is None
        assert create_broadcast(session, 98, 'متن') is None
        assert session.scalars(select(Broadcast)).all() == []


def test_worker_sends_every_delivery_and_records_failures(engine):
    broadcast_id = queue(engine, 'سلام', total=3)
    with Session(engine) as session, session.begin():
        assert claim_broadcast(session) == broadcast_id
    sent = []

    async def send(user_id, text):
        if user_id == 2:
            raise ValueError('chat not found')
        sent.append((user_id, text))

    delivered = asyncio.run(deliver_broadcast(send, engine, broadcast_id, batch=2, pause=0))
    with Session(engine) as session:
        progress = broadcast_progress(session, broadcast_id)
    assert delivered == 4
    assert sorted(sent) == [(1, 'سلام'), (3, 'سلام'), (99, 'سلام')]
    assert (progress['status_name'], progress['sent'], progress['failed'], progress['pending']) == ('پایان‌یافته', 3, 1, 0)
    assert 'chat not found' in describe_error(ValueError('chat not found'))
