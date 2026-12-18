"""Progress statistics from stored answers, score events and the mistake book.

Everything is computed for a window of the last N Tehran days, ending today in
Tehran: daily points come from score events, daily accuracy from the answers
saved with each practice exam plus the registration exam, and the most frequent
wrong chapter from the mistake book joined to each question's chapter. Nothing is
stored per day, so the page always reflects the newest data.
"""
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .models import Chapter, Exam, ExamItem, Question
from .practice_models import MistakeBook, PracticeAnswer, PracticeExam, PracticeOption, PracticeSnapshot, ScoreEvent
from .service import TEHRAN

WINDOWS = (7, 30)
CHART_WIDTH = 12


def local_date(value):
    if value is not None and getattr(value, 'tzinfo', None) is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(TEHRAN).date()


def window_days(window, now=None):
    today = local_date(now or datetime.now(timezone.utc))
    return [today - timedelta(days=offset) for offset in range(window - 1, -1, -1)]


def day_bounds(days):
    """UTC instants covering the first Tehran day up to the end of the last one."""
    first = datetime.combine(days[0], time(0, 0), tzinfo=TEHRAN).astimezone(timezone.utc)
    last = datetime.combine(days[-1] + timedelta(days=1), time(0, 0), tzinfo=TEHRAN).astimezone(timezone.utc)
    return first, last


def practice_facts(session, user_id, days):
    """Per-day answered, correct counts and correct answers per grade from practice exams."""
    start, end = day_bounds(days)
    rows = session.execute(
        select(PracticeAnswer.answered_at, PracticeAnswer.selected_position, PracticeAnswer.snapshot_id, PracticeSnapshot.question_id)
        .join(PracticeSnapshot, PracticeSnapshot.id == PracticeAnswer.snapshot_id)
        .join(PracticeExam, PracticeExam.id == PracticeAnswer.exam_id)
        .where(PracticeExam.user_id == user_id, PracticeAnswer.answered_at >= start, PracticeAnswer.answered_at < end)
    ).all()
    answered, correct, per_grade = {}, {}, {}
    if not rows:
        return answered, correct, per_grade
    correct_options = {(snapshot_id, position) for snapshot_id, position in session.execute(select(PracticeOption.snapshot_id, PracticeOption.position).where(PracticeOption.snapshot_id.in_({row[2] for row in rows}), PracticeOption.is_correct.is_(True))).all()}
    grades = dict(session.execute(select(Question.id, Question.grade).where(Question.id.in_({row[3] for row in rows}))).all())
    for answered_at, selected, snapshot_id, question_id in rows:
        day = local_date(answered_at)
        if day not in days:
            continue
        answered[day] = answered.get(day, 0) + 1
        if (snapshot_id, selected) in correct_options:
            correct[day] = correct.get(day, 0) + 1
            grade = grades.get(question_id)
            if grade is not None:
                per_grade[grade] = per_grade.get(grade, 0) + 1
    return answered, correct, per_grade


def legacy_facts(session, user_id, days):
    """The registration exam's single day, counted once when it finished inside the window."""
    exam = session.scalar(select(Exam).where(Exam.user_id == user_id, Exam.finished_at.is_not(None)).options(selectinload(Exam.items).selectinload(ExamItem.options)))
    if exam is None or exam.finished_at is None:
        return {}, {}, {}
    day = local_date(exam.finished_at)
    if day not in days:
        return {}, {}, {}
    answered = sum(1 for item in exam.items if item.selected_position is not None)
    correct = 0
    for item in exam.items:
        option = next((candidate for candidate in item.options if candidate.position == item.selected_position), None)
        if option is not None and option.is_correct:
            correct += 1
    if not answered:
        return {}, {}, {}
    return {day: answered}, {day: correct}, {}


def answer_facts(session, user_id, days):
    """Practice facts plus the registration exam, merged per Tehran day."""
    answered, correct, per_grade = practice_facts(session, user_id, days)
    legacy_answered, legacy_correct, _ = legacy_facts(session, user_id, days)
    for day, value in legacy_answered.items():
        answered[day] = answered.get(day, 0) + value
    for day, value in legacy_correct.items():
        correct[day] = correct.get(day, 0) + value
    return answered, correct, per_grade


def top_wrong_chapter(session, user_id):
    """Chapter with the most recorded mistakes; questions without a chapter are skipped."""
    rows = session.execute(
        select(Chapter.title, func.sum(MistakeBook.mistakes))
        .join(Question, Question.chapter_id == Chapter.id)
        .join(MistakeBook, MistakeBook.question_id == Question.id)
        .where(MistakeBook.user_id == user_id, MistakeBook.mistakes > 0)
        .group_by(Chapter.title)
        .order_by(func.sum(MistakeBook.mistakes).desc(), Chapter.title.asc())
        .limit(1)
    ).all()
    if not rows or not rows[0][0]:
        return None
    return {'title': rows[0][0], 'mistakes': int(rows[0][1] or 0)}


def progress_stats(session, user_id, window=7, now=None):
    """Numbers and a day-by-day series for the progress page."""
    if window not in WINDOWS:
        raise ValueError('window')
    days = window_days(window, now)
    points = {day: 0 for day in days}
    for day, total in session.execute(select(ScoreEvent.tehran_date, func.count(ScoreEvent.id)).where(ScoreEvent.user_id == user_id, ScoreEvent.tehran_date.in_(days)).group_by(ScoreEvent.tehran_date)).all():
        if day in points:
            points[day] = int(total)
    answered, correct, per_grade = answer_facts(session, user_id, days)
    series = [{'day': day, 'points': points[day], 'answered': answered.get(day, 0), 'correct': correct.get(day, 0)} for day in days]
    total_answered = sum(entry['answered'] for entry in series)
    total_correct = sum(entry['correct'] for entry in series)
    best = None
    if per_grade:
        best = max(sorted(per_grade), key=lambda grade: (per_grade[grade], grade))
    return {
        'step': 'stats',
        'window': window,
        'series': series,
        'points': sum(points.values()),
        'answered': total_answered,
        'correct': total_correct,
        'accuracy': round(100 * total_correct / total_answered) if total_answered else None,
        'active_days': sum(1 for entry in series if entry['answered'] or entry['points']),
        'best_grade': best,
        'best_grade_hits': per_grade.get(best, 0) if best else 0,
        'top_chapter': top_wrong_chapter(session, user_id),
    }


def chart_lines(series, width=CHART_WIDTH):
    """Simple text bars of daily points, scaled to the busiest day of the window."""
    peak = max((entry['points'] for entry in series), default=0)
    lines = []
    for entry in series:
        if peak and entry['points']:
            bar = '█' * max(1, round(width * entry['points'] / peak))
        else:
            bar = '·'
        detail = f" ({entry['correct']}/{entry['answered']})" if entry['answered'] else ''
        lines.append(f"{entry['day'].strftime('%m-%d')} {bar} {entry['points']}{detail}")
    return lines
