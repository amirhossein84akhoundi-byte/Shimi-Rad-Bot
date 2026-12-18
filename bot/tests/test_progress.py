"""Leaderboard, exam history and referrals."""
import os
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from shimirad.models import Base, Question, QuestionOption, User
from shimirad.practice import answer_practice, start_practice
from shimirad.practice_models import ScoreEvent
from shimirad.progress_history import exam_history, leaderboard, referral_state, register_referral, score_history, score_totals, tehran_today, user_rank
from shimirad.service import TEHRAN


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


def seed_users(session, *user_ids):
    for user_id in user_ids:
        session.add(User(id=user_id, name=f'user {user_id}', grade=10, avatar='x'))


def seed(session, total=3):
    for index in range(total):
        session.add(Question(grade=10, text=f'question {index}', options=[QuestionOption(position=number, text=f'option {number}', is_correct=number == 2) for number in range(1, 5)]))


def answer_all_correctly(engine, user_id, answered_at=None):
    state = start_practice(engine, user_id, 10, 'package')
    while state['step'] == 'practice_question':
        state = answer_practice(engine, user_id, state['current']['id'], 2, answered_at=answered_at)
    assert state['step'] == 'practice_result'
    return state


def test_leaderboard_tehran_day_and_rank(engine):
    with Session(engine) as session, session.begin():
        seed_users(session, 31, 32)
        seed(session, total=2)
    day_one = datetime(2025, 1, 1, 20, 30, tzinfo=timezone.utc)  # 00:00 next Tehran day.
    day_two = datetime(2025, 1, 2, 20, 30, tzinfo=timezone.utc)
    answer_all_correctly(engine, 31, answered_at=day_one)
    answer_all_correctly(engine, 32, answered_at=day_two)
    with Session(engine) as session:
        assert tehran_today(day_one).isoformat() == '2025-01-02'
        assert score_totals(session, [31, 32]) == {31: 2, 32: 2}
        assert [entry['user_id'] for entry in leaderboard(session, day=tehran_today(day_one))] == [31]
        assert [entry['user_id'] for entry in leaderboard(session, day=tehran_today(day_two))] == [32]
        assert score_totals(session, [31, 32], day=tehran_today(day_one)) == {31: 2, 32: 0}
        assert leaderboard(session, day=tehran_today(day_one))[0]['points'] == 2
        assert user_rank(session, 31) == 1  # Tie broken by smaller id.
        assert user_rank(session, 31, day=tehran_today(day_two)) is None
        assert user_rank(session, 32, day=tehran_today(day_two)) == 1
        assert user_rank(session, 999) is None
        assert leaderboard(session)[0]['name'] == 'user 31'


def test_exam_and_score_history(engine):
    with Session(engine) as session, session.begin():
        seed_users(session, 41)
        seed(session, total=2)
    answer_all_correctly(engine, 41)
    unfinished = start_practice(engine, 41, 10, 'unlimited')
    assert unfinished['step'] == 'practice_question'
    with Session(engine) as session:
        history = exam_history(session, 41)
        assert [(entry['mode'], entry['finished']) for entry in history] == [('unlimited', False), ('package', True)]
        assert history[1]['score'] == 2 and history[1]['total'] == 2
        scores = score_history(session, 41)
        assert len(scores) == 2 and all(entry['mode'] == 'package' for entry in scores)
        assert scores[0]['tehran_date'] == tehran_today()


def test_referrals_without_rewards(engine):
    with Session(engine) as session, session.begin():
        seed_users(session, 51, 52, 53)
    with Session(engine) as session, session.begin():
        assert register_referral(session, 51, 52) is not None
        assert register_referral(session, 51, 52) is None
        assert register_referral(session, 52, 52) is None
        assert register_referral(session, 52, 999) is None
    with Session(engine) as session:
        assert referral_state(session, 51, bot_username='shimiradbot') == {'step': 'referral', 'invites': 1, 'referred_by': None, 'link': 'https://t.me/shimiradbot?start=ref_51', 'reward': None}
        assert referral_state(session, 52)['referred_by'] == 51
        assert referral_state(session, 53)['invites'] == 0
