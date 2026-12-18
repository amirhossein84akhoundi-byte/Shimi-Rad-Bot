"""Job queue, persisted prompts and avatar table (new in migration 011)."""
import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from shimirad.jobs import claim, enqueue, finish, job_state, queue_summary, release_expired
from shimirad.models import Avatar, Base, User, UserSession
from shimirad.service import SESSION_TTL, avatar_choices, clear_session, peek_session, set_session, take_session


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


def test_enqueue_is_idempotent_while_a_job_is_open(engine):
    seed(engine, 1)
    with Session(engine) as session, session.begin():
        first = enqueue(session, 'broadcast', 5).id
        assert enqueue(session, 'broadcast', 5).id == first
    with Session(engine) as session:
        assert queue_summary(session) == {'queued': 1, 'running': 0, 'done': 0, 'failed': 0}
    with pytest.raises(ValueError):
        with Session(engine) as session:
            enqueue(session, 'unknown', 1)


def test_claim_finish_and_retry_with_a_cap(engine):
    seed(engine, 1)
    now = datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc)
    with Session(engine) as session, session.begin():
        job_id = enqueue(session, 'broadcast', 7, now).id
    for attempt in (1, 2):
        with Session(engine) as session, session.begin():
            claimed = claim(session, 'broadcast', now)
            assert claimed['id'] == job_id and claimed['attempts'] == attempt
            assert finish(session, job_id, False, 'ارسال نشد', now) == 'queued'
        now = now + timedelta(hours=1)
        with Session(engine) as session, session.begin():
            job = session.scalars(select(__import__('shimirad.models', fromlist=['Job']).Job)).one()
            job.run_after = now
    with Session(engine) as session, session.begin():
        assert claim(session, 'broadcast', now)['attempts'] == 3
        assert finish(session, job_id, False, 'ارسال نشد', now) == 'failed'
    with Session(engine) as session:
        state = job_state(session, 'broadcast', 7)
        assert (state['status'], state['attempts'], state['error']) == ('failed', 3, 'ارسال نشد')


def test_expired_lease_returns_the_job_and_fails_it_after_the_cap(engine):
    seed(engine, 1)
    now = datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc)
    with Session(engine) as session, session.begin():
        enqueue(session, 'broadcast', 9, now)
        claim(session, 'broadcast', now)
    # Still inside the lease: nothing happens.
    with Session(engine) as session, session.begin():
        assert release_expired(session, now + timedelta(minutes=1)) == {'released': 0, 'failed': 0}
    with Session(engine) as session, session.begin():
        assert release_expired(session, now + timedelta(minutes=30)) == {'released': 1, 'failed': 0}
    with Session(engine) as session:
        assert job_state(session, 'broadcast', 9)['status'] == 'queued'
    # A job that already used all its attempts is closed instead of retried forever.
    from shimirad.models import Job

    clock = now + timedelta(minutes=30)
    for _ in range(2):
        with Session(engine) as session, session.begin():
            assert claim(session, 'broadcast', clock) is not None
            session.scalars(select(Job)).one().started_at = clock - timedelta(hours=1)
        with Session(engine) as session, session.begin():
            release_expired(session, clock)
    with Session(engine) as session:
        assert job_state(session, 'broadcast', 9)['status'] == 'failed'
        assert job_state(session, 'broadcast', 9)['attempts'] == 3


def test_pending_prompt_survives_and_expires(engine):
    seed(engine, 2)
    now = datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        set_session(engine, 2, 'unknown-kind')
    set_session(engine, 2, 'receipt', '3', now)
    assert peek_session(engine, 2, now) == {'kind': 'receipt', 'data': '3'}
    # Wrong kind is not taken and not consumed.
    assert take_session(engine, 2, 'setting', now) is None
    assert peek_session(engine, 2, now)['kind'] == 'receipt'
    assert take_session(engine, 2, 'receipt', now) == {'kind': 'receipt', 'data': '3'}
    assert peek_session(engine, 2, now) is None
    # A prompt older than the TTL is ignored, so an old "send the receipt" does not fire.
    set_session(engine, 2, 'setting', 'brand_name', now)
    later = now + SESSION_TTL + timedelta(minutes=1)
    assert peek_session(engine, 2, later) is None
    assert take_session(engine, 2, None, later) is None
    clear_session(engine, 2)
    set_session(engine, 2, 'export_range', None, now)
    clear_session(engine, 2)
    with Session(engine) as session:
        assert session.scalars(select(UserSession)).all() == []


def test_avatars_come_from_the_table_with_a_fallback(engine):
    seed(engine, 3)
    with Session(engine) as session:
        assert avatar_choices(session) == [('⚗️', ''), ('🧪', ''), ('🔬', ''), ('🧬', '')]
    with Session(engine) as session, session.begin():
        session.add_all([Avatar(code='🧪', label='لوله آزمایش', position=2, active=True), Avatar(code='⚗️', label='آزمایشگاه', position=1, active=True), Avatar(code='🅧', label='غیرفعال', position=3, active=False)])
    with Session(engine) as session:
        assert avatar_choices(session) == [('⚗️', 'آزمایشگاه'), ('🧪', 'لوله آزمایش')]
