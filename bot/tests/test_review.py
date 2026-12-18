"""Mistake book, review exams and mastery."""
import os
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from shimirad.models import Base, Question, QuestionOption, User
from shimirad.practice import answer_practice, start_practice, start_review
from shimirad.practice_models import MistakeBook
from shimirad.review import mastery_status, mistake_book_state


@pytest.fixture
def engine():
    from shimirad import practice_models  # noqa: F401 — register tables with Base.metadata
    url = os.getenv('TEST_DATABASE_URL') or 'sqlite://'
    engine = create_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


def seed(session, total=3):
    for index in range(total):
        session.add(Question(grade=10, text=f'question {index}', options=[QuestionOption(position=number, text=f'option {number}', is_correct=number == 2) for number in range(1, 5)]))


def test_practice_feeds_mistakes_and_review_clears_them(engine):
    with Session(engine) as session, session.begin():
        session.add(User(id=21, name='N', grade=10, avatar='x'))
        seed(session)
    state = start_practice(engine, 21, 10, 'package')
    assert state['mode'] == 'package'
    assert answer_practice(engine, 21, state['current']['id'], 1)['step'] == 'practice_question'
    # The package exam stays active until every question is answered; finish it first.
    while True:
        with Session(engine) as session:
            pending = answer_practice(engine, 21, -1, 1)
        if pending['step'] == 'practice_result':
            break
        state = answer_practice(engine, 21, pending['current']['id'], 2)
        if state['step'] == 'practice_result':
            break
    with Session(engine) as session:
        assert mistake_book_state(session, 21, 10)['total_open'] == 1
        assert mastery_status(session, 21, 10) == {'step': 'mastery', 'grade': 10, 'total': 3, 'mastered': 2, 'needs_review': 1, 'untouched': 0}
    review = start_review(engine, 21, 10)
    assert review['step'] == 'practice_question' and review['mode'] == 'review'
    # Review exams never touch lives and never expire: answering keeps the recorded status current.
    assert review['lives'] == 3
    assert answer_practice(engine, 21, review['current']['id'], 2)['step'] == 'practice_result'
    with Session(engine) as session:
        assert mistake_book_state(session, 21, 10)['total_open'] == 0
        assert mastery_status(session, 21, 10)['mastered'] == 3


def test_review_empty_and_mastery_untouched(engine):
    with Session(engine) as session, session.begin():
        session.add(User(id=22, name='N', grade=10, avatar='x'))
        seed(session, total=1)
    assert start_review(engine, 22, 10) == {'step': 'review_empty'}
    with Session(engine) as session:
        assert mastery_status(session, 22, 10) == {'step': 'mastery', 'grade': 10, 'total': 1, 'mastered': 0, 'needs_review': 0, 'untouched': 1}
        assert mistake_book_state(session, 22, 10) == {'step': 'mistakes', 'grade': 10, 'entries': [], 'total_open': 0}


def test_mastery_survives_bank_text_changes(engine):
    with Session(engine) as session, session.begin():
        session.add(User(id=23, name='N', grade=10, avatar='x'))
        seed(session, total=1)
    correct_id = start_practice(engine, 23, 10, 'package')['current']['id']
    assert answer_practice(engine, 23, correct_id, 2)['step'] == 'practice_result'
    with Session(engine) as session, session.begin():
        for question in session.scalars(select(Question)):
            question.text = 'edited'
    with Session(engine) as session:
        entry = session.scalar(select(MistakeBook))
        assert (entry.corrects, entry.mastered) == (1, True)
        assert mastery_status(session, 23, 10)['mastered'] == 1


def test_initial_exam_mistakes_and_points_are_recorded(engine):
    """The first exam now books mistakes and daily points by question id, not by text."""
    from types import SimpleNamespace

    from shimirad.models import ExamItem
    from shimirad.practice_models import ScoreEvent

    options = [SimpleNamespace(position=1, is_correct=False), SimpleNamespace(position=2, is_correct=True)]
    with Session(engine) as session, session.begin():
        session.add(User(id=24, name='N', grade=10, avatar='x'))
        question = Question(grade=10, text='legacy?', options=[QuestionOption(position=n, text=f'o{n}', is_correct=n == 2) for n in range(1, 5)])
        session.add(question)
        session.flush()
        question_id = question.id
    # A wrong answer on the first question and a correct one on a second copy.
    with Session(engine) as session, session.begin():
        from shimirad.service import record_initial_exam

        record_initial_exam(session, 24, [SimpleNamespace(id=1, question_id=question_id, selected_position=1, options=options)], datetime.now(timezone.utc))
        record_initial_exam(session, 24, [SimpleNamespace(id=2, question_id=question_id, selected_position=2, options=options)], datetime.now(timezone.utc))
    with Session(engine) as session:
        entry = session.scalar(select(MistakeBook))
        assert (entry.mistakes, entry.corrects, entry.mastered) == (1, 1, True)
        events = session.scalars(select(ScoreEvent)).all()
        # One point only: the (user, question, Tehran day) key absorbs the repeat.
        assert len(events) == 1 and events[0].exam_item_id == 2 and events[0].answer_id is None
    # An item without a question link is skipped instead of being guessed by text.
    with Session(engine) as session, session.begin():
        from shimirad.service import record_initial_exam

        record_initial_exam(session, 24, [SimpleNamespace(id=3, question_id=None, selected_position=2, options=options)], datetime.now(timezone.utc))
    with Session(engine) as session:
        assert len(session.scalars(select(ScoreEvent)).all()) == 1
