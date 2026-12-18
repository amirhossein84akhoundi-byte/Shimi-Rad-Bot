"""Practice engine tests. PostgreSQL when TEST_DATABASE_URL is set; SQLite otherwise."""
import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import shimirad.practice as practice_module
from shimirad.models import Base, Question, QuestionOption, User
from shimirad.practice import answer_practice, start_practice
from shimirad.practice_models import PracticeAnswer, ScoreEvent


@pytest.fixture
def engine(monkeypatch):
    from shimirad import practice_models  # noqa: F401 — register tables with Base.metadata
    url = os.getenv('TEST_DATABASE_URL') or 'sqlite://'
    engine = create_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    if url == 'sqlite://':
        # SQLite accepts duplicate tehran dates; emulate the PostgreSQL unique key here.
        real_add = Session.add

        def guarded_add(self, instance):
            if isinstance(instance, ScoreEvent):
                existing = self.scalar(select(ScoreEvent).where(ScoreEvent.user_id == instance.user_id, ScoreEvent.question_id == instance.question_id, ScoreEvent.tehran_date == instance.tehran_date))
                if existing is not None:
                    raise IntegrityError('uq_score_user_question_day', None, Exception('duplicate score'))
            return real_add(self, instance)

        monkeypatch.setattr(Session, 'add', guarded_add)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


def seed(session, total=3):
    for index in range(total):
        session.add(Question(grade=10, text=f'question {index}', options=[QuestionOption(position=number, text=f'option {number}', is_correct=number == 2) for number in range(1, 5)]))


def test_package_snapshot_points_and_duration(engine):
    with Session(engine) as session, session.begin():
        session.add(User(id=7, name='N', grade=10, avatar='x'))
        seed(session)
    state = start_practice(engine, 7, 10, 'package')
    assert (state['step'], state['mode'], state['lives']) == ('practice_question', 'package', 3)
    first_text = state['current']['text']
    # Question-bank edits must not leak into the already snapshotted exam.
    with Session(engine) as session, session.begin():
        for question in session.scalars(select(Question)):
            question.text = 'changed'
            for option in question.options:
                option.text = 'changed'
    again = start_practice(engine, 7, 10, 'package')
    assert again['current']['text'] == first_text
    state = again
    state = answer_practice(engine, 7, state['current']['id'], 1)
    assert state['correct'] == 0 and state['points'] == 0 and state['lives'] == 3
    for _ in range(2):
        state = answer_practice(engine, 7, state['current']['id'], 2)
    assert state['step'] == 'practice_result'
    assert (state['correct'], state['points'], state['answered']) == (2, 2, 3)
    assert state['seconds'] >= 0
    with Session(engine) as session:
        assert session.scalar(select(ScoreEvent)).tehran_date is not None
        assert {question.text for question in session.scalars(select(Question))} == {'changed'}


def test_unlimited_lives_recycle_and_daily_unique_point(engine):
    with Session(engine) as session, session.begin():
        session.add(User(id=8, name='N', grade=10, avatar='x'))
        seed(session, total=1)
    state = start_practice(engine, 8, 10, 'unlimited')
    assert state['lives'] == 3 and state['correct'] == 0
    # Repeat correct answers to the same recycled question: the DB unique key keeps one point.
    for _ in range(3):
        state = answer_practice(engine, 8, state['current']['id'], 2)
        assert state['step'] == 'practice_question'
    assert (state['points'], state['correct'], state['lives']) == (1, 3, 3)
    assert state['current']['position'] == 4
    # Three wrong answers end the run, without any timer involved.
    for _ in range(3):
        state = answer_practice(engine, 8, state['current']['id'], 1)
    assert state['finished'] and state['lives'] == 0 and state['finished_local']
    assert (state['answered'], state['points']) == (6, 1)
    assert state['seconds'] >= 0


def test_timezone_boundary_and_resume(engine):
    with Session(engine) as session, session.begin():
        session.add(User(id=9, name='N', grade=10, avatar='x'))
        seed(session, total=2)
    day_one = datetime(2025, 1, 1, 20, 30, tzinfo=timezone.utc)  # 00:00 next day in Tehran.
    day_two = day_one + timedelta(hours=5)
    first = start_practice(engine, 9, 10, 'unlimited')
    assert answer_practice(engine, 9, first['current']['id'], 2, answered_at=day_one)['points'] == 1
    resumed = start_practice(engine, 9, 10, 'unlimited')
    assert resumed['exam_id'] == first['exam_id'] and resumed['current']['position'] == 2
    assert answer_practice(engine, 9, resumed['current']['id'], 2, answered_at=day_two)['points'] == 2


def test_invalid_inputs_never_finish(engine):
    assert start_practice(engine, 10, 9, 'package') == {'step': 'practice_unavailable'}
    with Session(engine) as session, session.begin():
        session.add(User(id=11, name='N', grade=10, avatar='x'))
    assert start_practice(engine, 11, 10, 'package') == {'step': 'practice_unavailable'}
    with Session(engine) as session:
        assert session.scalar(select(PracticeAnswer)) is None
    with pytest.raises(ValueError):
        start_practice(engine, 11, 10, 'other')
