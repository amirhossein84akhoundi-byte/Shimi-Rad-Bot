"""Daily reminder settings, scheduled jobs and worker delivery."""
import asyncio
import os
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from shimirad.models import Base, ReminderConfig, ReminderJob, User
from shimirad.reminders import REMINDER_TEXT, claim_reminder, enqueue_due, finish_reminder, local_now, next_enabled_date, release_stuck, reminder_confirmation, reminder_state, reminder_summary, schedule_time, set_reminder, valid_time
from shimirad.worker import deliver_reminders


@pytest.fixture
def engine():
    url = os.getenv('TEST_DATABASE_URL') or 'sqlite://'
    engine = create_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


def seed(engine, *user_ids):
    with Session(engine) as session, session.begin():
        session.add_all(User(id=user_id, name=f'U{user_id}', grade=10, avatar='x') for user_id in user_ids)


def test_setting_is_saved_turned_off_and_keeps_the_time(engine):
    seed(engine, 71)
    with Session(engine) as session, session.begin():
        assert set_reminder(session, 71, True, 24, 0) is None
        assert set_reminder(session, 99, True, 20, 0) is None
        assert set_reminder(session, 71, True, 21, 45) is not None
    with Session(engine) as session:
        assert reminder_state(session, 71) == {'step': 'reminder', 'enabled': True, 'hour': 21, 'minute': 45, 'time': '21:45'}
    with Session(engine) as session, session.begin():
        set_reminder(session, 71, False, 21, 45)
    with Session(engine) as session:
        state = reminder_state(session, 71)
        assert (state['enabled'], state['time']) == (False, '21:45')
        assert reminder_state(session, 72)['enabled'] is False
    assert valid_time(0, 0) and valid_time(23, 59) and not valid_time(-1, 0) and not valid_time(0, 60)


def test_jobs_are_one_per_tehran_day_and_only_after_the_local_time(engine):
    seed(engine, 73)
    with Session(engine) as session, session.begin():
        set_reminder(session, 73, True, 20, 0)
    # 16:29 UTC is 19:59 in Tehran: not yet.
    early = datetime(2026, 5, 1, 16, 29, tzinfo=timezone.utc)
    with Session(engine) as session, session.begin():
        assert enqueue_due(session, early) == []
    # 16:30 UTC is exactly 20:00 in Tehran.
    due = datetime(2026, 5, 1, 16, 30, tzinfo=timezone.utc)
    with Session(engine) as session, session.begin():
        jobs = enqueue_due(session, due)
        assert len(jobs) == 1 and jobs[0].tehran_date.isoformat() == '2026-05-01'
    with Session(engine) as session, session.begin():
        assert enqueue_due(session, due + timedelta(minutes=5)) == []
        # The next Tehran day gets its own job.
        assert len(enqueue_due(session, due + timedelta(days=1))) == 1
    # The Tehran day boundary is not the UTC day: 21:00 UTC is already tomorrow in Tehran.
    assert local_now(datetime(2026, 5, 1, 21, 0, tzinfo=timezone.utc)).date().isoformat() == '2026-05-02'
    assert schedule_time(20, 0, date(2026, 5, 1)) == datetime(2026, 5, 1, 16, 30, tzinfo=timezone.utc)
    assert schedule_time(0, 0, date(2026, 5, 1)) == datetime(2026, 4, 30, 20, 30, tzinfo=timezone.utc)


def test_disabled_reminder_creates_no_job(engine):
    seed(engine, 74)
    with Session(engine) as session, session.begin():
        set_reminder(session, 74, False, 20, 0)
    with Session(engine) as session, session.begin():
        assert enqueue_due(session, datetime(2026, 5, 1, 18, 0, tzinfo=timezone.utc)) == []
    assert next_enabled_date(20, 0, datetime(2026, 5, 1, 16, 0, tzinfo=timezone.utc)).isoformat() == '2026-05-01'
    assert next_enabled_date(20, 0, datetime(2026, 5, 1, 17, 0, tzinfo=timezone.utc)).isoformat() == '2026-05-02'


def test_worker_sends_due_reminders_and_records_each_failure(engine):
    seed(engine, 75, 76)
    with Session(engine) as session, session.begin():
        set_reminder(session, 75, True, 20, 0)
        set_reminder(session, 76, True, 20, 0)
    sent = []
    now = datetime(2026, 5, 1, 17, 0, tzinfo=timezone.utc)

    async def send(user_id, text):
        if user_id == 76:
            raise RuntimeError('chat not found')
        sent.append((user_id, text))

    delivered = asyncio.run(deliver_reminders(send, engine, limit=10, now=now))
    assert delivered == 2 and sent == [(75, REMINDER_TEXT)]
    with Session(engine) as session:
        jobs = {job.user_id: job for job in session.scalars(select(ReminderJob))}
        assert (jobs[75].status, jobs[75].sent_at is not None) == ('sent', True)
        assert jobs[76].status == 'failed' and 'chat not found' in jobs[76].error
        assert reminder_summary(session, now=now) == {'step': 'reminder_panel', 'enabled': 2, 'pending': 0, 'sent': 1, 'failed': 1}
    # A finished job is never claimed twice.
    assert asyncio.run(deliver_reminders(send, engine, limit=10, now=now)) == 0


def test_confirmation_text_states_the_tehran_time(engine):
    seed(engine, 78)
    with Session(engine) as session, session.begin():
        set_reminder(session, 78, True, 7, 15)
    with Session(engine) as session:
        state = reminder_state(session, 78)
    early = datetime(2026, 5, 1, 1, 0, tzinfo=timezone.utc)  # 05:30 Tehran, before 07:15.
    assert reminder_confirmation(state, early).startswith('یادآوری روشن شد: هر روز ساعت 07:15')
    assert '2026-05-01' in reminder_confirmation(state, early)
    late = datetime(2026, 5, 1, 5, 0, tzinfo=timezone.utc)  # 09:30 Tehran, after 07:15.
    assert '2026-05-02' in reminder_confirmation(state, late)
    state.update(enabled=False)
    assert reminder_confirmation(state).startswith('یادآوری خاموش شد')


def test_claim_and_stuck_recovery_are_safe_to_restart(engine):
    seed(engine, 77)
    with Session(engine) as session, session.begin():
        set_reminder(session, 77, True, 10, 0)
    now = datetime(2026, 5, 1, 8, 0, tzinfo=timezone.utc)
    with Session(engine) as session, session.begin():
        enqueue_due(session, now)
        job = claim_reminder(session, now)
    assert job is not None and job['user_id'] == 77
    with Session(engine) as session, session.begin():
        assert claim_reminder(session, now) is None
        assert release_stuck(session, now + timedelta(seconds=60)) == 0
        assert release_stuck(session, now + timedelta(seconds=1200)) == 1
    with Session(engine) as session, session.begin():
        assert claim_reminder(session, now)['id'] == job['id']
        finish_reminder(session, job['id'], True, now=now)
        assert finish_reminder(session, job['id'], True, now=now) is None
    with Session(engine) as session:
        assert session.scalar(select(ReminderConfig)).enabled is True
