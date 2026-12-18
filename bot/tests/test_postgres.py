"""PostgreSQL integration test; explicitly opt in with TEST_DATABASE_URL (destructive)."""
import os

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from shimirad.models import Base, Question, QuestionOption, UserContact
from shimirad import practice_models  # noqa: F401 — create practice tables too
from shimirad.service import free_package, progress


@pytest.fixture
def engine():
    url = os.getenv('TEST_DATABASE_URL')
    if not url:
        pytest.skip('Set TEST_DATABASE_URL to a disposable PostgreSQL database')
    engine = create_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_registration_resume_snapshot_and_result(engine):
    with Session(engine) as session, session.begin():
        for i in range(10):
            session.add(Question(grade=10, text=f'question {i}', options=[QuestionOption(position=n, text=f'option {n}', is_correct=n == 2) for n in range(1, 5)]))
    assert progress(engine, 123)['step'] == 'name'
    assert free_package(engine, 123) is None
    assert progress(engine, 123, text='10')['step'] == 'grade'
    assert progress(engine, 123, text='10')['step'] == 'avatar'
    first = progress(engine, 123, text='🧪')
    assert first['step'] == 'question'
    with Session(engine) as session, session.begin():
        for q in session.scalars(select(Question)):
            q.text = 'changed'
            for option in q.options:
                option.text = 'changed'
    assert progress(engine, 123)['text'] == first['text']
    assert progress(engine, 123)['options'] == first['options']
    second = progress(engine, 123, answer=(first['id'], 2))
    assert second['position'] == 2
    # A repeated click on an old question must not answer the next one.
    assert progress(engine, 123, answer=(first['id'], 2))['id'] == second['id']
    state = second
    for _ in range(9):
        state = progress(engine, 123, answer=(state['id'], 2))
    assert state['step'] == 'result'
    assert state['score'] == 10
    assert not state['has_contact']
    assert progress(engine, 123) == state
    package = free_package(engine, 123)
    assert package['step'] == 'package' and package['total'] == 10
    assert free_package(engine, 123, 999)['index'] == 9
    assert progress(engine, 123, contact=(456, '+989111111111'))['invalid_contact']
    assert progress(engine, 123, contact=(None, '+989111111111'))['invalid_contact']
    assert not progress(engine, 123, text='+989111111111')['has_contact']
    assert progress(engine, 123, contact=(123, '+989123456789'))['has_contact']
    assert progress(engine, 123)['has_contact']
    with Session(engine) as session:
        assert session.get(UserContact, 123).phone_number == '+989123456789'
