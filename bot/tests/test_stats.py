"""Progress statistics tests; PostgreSQL when TEST_DATABASE_URL is set."""
import os
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from shimirad.models import Base, Chapter, Question, QuestionOption, User
from shimirad.practice_models import MistakeBook, PracticeAnswer, PracticeExam, PracticeOption, PracticeSnapshot, ScoreEvent
from shimirad.stats import chart_lines, day_bounds, progress_stats, top_wrong_chapter, window_days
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


def build(engine, user_id=81, grade=10, chapter='فصل ۱'):
    """One user, one chapter, and two questions whose option 1 is correct."""
    with Session(engine) as session, session.begin():
        session.add(User(id=user_id, name='N', grade=grade, avatar='x'))
        row = Chapter(grade=grade, title=chapter, position=1)
        session.add(row)
        session.flush()
        for index in range(2):
            session.add(Question(grade=grade, chapter_id=row.id, text=f'q{index}', options=[QuestionOption(position=number, text=f'o{number}', is_correct=number == 1) for number in range(1, 5)]))


def add_answer(engine, user_id, answered_at, correct=True):
    """Save one answered practice exam question at a Tehran-local instant."""
    with Session(engine) as session, session.begin():
        question = session.query(Question).filter(Question.grade == 10).first()
        exam = PracticeExam(user_id=user_id, mode='package', started_at=answered_at, finished_at=answered_at, lives=3, answered=1, correct=int(correct), points=int(correct))
        exam.snapshots.append(PracticeSnapshot(question_id=question.id, position=1, question_text=question.text, options=[PracticeOption(position=number, text=f'o{number}', is_correct=number == 1) for number in range(1, 5)]))
        session.add(exam)
        session.flush()
        snapshot = exam.snapshots[0]
        answer = PracticeAnswer(exam_id=exam.id, snapshot_id=snapshot.id, sequence=1, selected_position=1 if correct else 2, answered_at=answered_at)
        session.add(answer)
        session.flush()
        if correct:
            session.add(ScoreEvent(user_id=user_id, question_id=question.id, answer_id=answer.id, tehran_date=answered_at.astimezone(TEHRAN).date()))


def test_window_days_and_local_day_bounds():
    now = datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc)
    assert window_days(7, now)[0].isoformat() == '2026-05-04'
    assert window_days(30, now)[0].isoformat() == '2026-04-11'
    assert window_days(7, now)[-1] == window_days(1, now)[-1]
    assert window_days(7, datetime(2026, 5, 10, 21, 0, tzinfo=timezone.utc))[-1].isoformat() == '2026-05-11'
    days = window_days(7, now)
    first, last = day_bounds(days)
    # Tehran midnight is 20:30 UTC the evening before.
    assert first == datetime(2026, 5, 3, 20, 30, tzinfo=timezone.utc)
    assert last == datetime(2026, 5, 10, 20, 30, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        progress_stats(None, 81, window=5)


def test_empty_history_reports_zeroes(engine):
    build(engine)
    now = datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc)
    with Session(engine) as session:
        stats = progress_stats(session, 81, 7, now)
    assert (stats['points'], stats['answered'], stats['correct'], stats['accuracy'], stats['active_days']) == (0, 0, 0, None, 0)
    assert stats['best_grade'] is None and stats['top_chapter'] is None
    assert len(stats['series']) == 7
    assert set(chart_lines(stats['series'])) == {f"{entry['day'].strftime('%m-%d')} · 0" for entry in stats['series']}


def test_points_accuracy_active_days_and_best_grade(engine):
    build(engine)
    now = datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc)
    today = now.astimezone(TEHRAN)
    yesterday = today - timedelta(days=1)
    add_answer(engine, 81, today, correct=True)
    add_answer(engine, 81, today, correct=False)
    add_answer(engine, 81, yesterday, correct=True)
    # Outside the seven-day window.
    add_answer(engine, 81, today - timedelta(days=20), correct=True)
    with Session(engine) as session:
        stats = progress_stats(session, 81, 7, now)
    assert (stats['points'], stats['answered'], stats['correct']) == (2, 3, 2)
    assert stats['accuracy'] == 67
    assert stats['active_days'] == 2
    assert (stats['best_grade'], stats['best_grade_hits']) == (10, 2)
    assert stats['series'][-1]['points'] == 1 and stats['series'][-1]['answered'] == 2
    widened = None
    with Session(engine) as session:
        widened = progress_stats(session, 81, 30, now)
    assert (widened['points'], widened['answered'], widened['active_days']) == (3, 4, 3)


def test_top_wrong_chapter_comes_from_the_mistake_book(engine):
    build(engine, chapter='فصل استوکیومتری')
    with Session(engine) as session:
        question = session.query(Question).first()
        other = Chapter(grade=10, title='فصل دیگر', position=2)
        session.add(other)
        session.flush()
        second = session.query(Question).offset(1).first()
        second.chapter_id = other.id
        session.add_all([MistakeBook(user_id=81, question_id=question.id, mistakes=3, corrects=1, mastered=False), MistakeBook(user_id=81, question_id=second.id, mistakes=1, corrects=0, mastered=False)])
        session.commit()
    with Session(engine) as session:
        assert top_wrong_chapter(session, 81) == {'title': 'فصل استوکیومتری', 'mistakes': 3}
        assert top_wrong_chapter(session, 82) is None


def test_chart_bars_scale_to_the_busiest_day():
    days = [date(2026, 5, 1), date(2026, 5, 2), date(2026, 5, 3)]
    series = [{'day': day, 'points': points, 'answered': answered, 'correct': 0} for day, points, answered in zip(days, (0, 6, 3), (0, 6, 3))]
    lines = chart_lines(series, width=12)
    assert lines[0] == '05-01 · 0'
    assert lines[1].endswith('6 (0/6)') and lines[1].count('█') == 12
    assert lines[2].count('█') == 6
