from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .models import Question
from .practice_models import MistakeBook

REVIEW_SIZE = 10


def record_answer(session, user_id, question_id, is_correct, at):
    """Persist one graded answer into the mistake book (upsert per user and question)."""
    entry = session.scalar(select(MistakeBook).where(MistakeBook.user_id == user_id, MistakeBook.question_id == question_id).with_for_update())
    if entry is None:
        entry = MistakeBook(user_id=user_id, question_id=question_id, mistakes=0, corrects=0, mastered=False, first_seen_at=at)
        session.add(entry)
        session.flush()
    if is_correct:
        entry.corrects += 1
        entry.last_correct_at = at
        wrong_at = entry.last_wrong_at if entry.last_wrong_at is None or entry.last_wrong_at.tzinfo else entry.last_wrong_at.replace(tzinfo=timezone.utc)
        entry.mastered = entry.mistakes == 0 or (wrong_at is not None and at >= wrong_at)
    else:
        entry.mistakes += 1
        entry.last_wrong_at = at
        entry.mastered = False
    session.flush()


def record_initial_exam(session, user_id, items, at):
    """Book the registration exam: mistake book entries and daily points by question id.

    Each item carries the question it was copied from, so a later edit to the bank
    cannot move the result to another question. The daily unique key on
    (user, question, Tehran day) still decides whether a point is awarded once.
    """
    from datetime import timezone

    from sqlalchemy.exc import IntegrityError

    from .practice_models import ScoreEvent
    from .service import TEHRAN

    if at is not None and getattr(at, 'tzinfo', None) is None:
        at = at.replace(tzinfo=timezone.utc)
    day = at.astimezone(TEHRAN).date() if at is not None else None
    for item in items:
        if item.question_id is None or item.selected_position is None:
            continue
        correct_option = next((option.position for option in item.options if option.is_correct), None)
        if correct_option is None:
            continue
        is_correct = item.selected_position == correct_option
        record_answer(session, user_id, item.question_id, is_correct, at)
        if is_correct and day is not None:
            try:
                with session.begin_nested():
                    session.add(ScoreEvent(user_id=user_id, question_id=item.question_id, exam_item_id=item.id, tehran_date=day))
            except IntegrityError:
                pass


def user_grade(session, user_id):
    from .models import User  # Local import: service already imports this module at startup.

    user = session.get(User, user_id)
    return user.grade if user else None


def mistake_entries(session, user_id, grade, limit=20):
    """Questions answered wrong at least once and not yet mastered, most recent first."""
    rows = session.scalars(select(MistakeBook).where(MistakeBook.user_id == user_id, MistakeBook.mistakes > 0, MistakeBook.mastered.is_(False)).order_by(MistakeBook.last_wrong_at.desc()).limit(limit)).all()
    entries = []
    for entry in rows:
        question = session.get(Question, entry.question_id, options=[selectinload(Question.options)])
        if question is None or question.grade != grade or len(question.options) != 4 or sum(o.is_correct for o in question.options) != 1:
            continue
        entries.append({'question_id': question.id, 'text': question.text, 'mistakes': entry.mistakes, 'corrects': entry.corrects, 'last_wrong_at': entry.last_wrong_at})
    return entries


def mastery_status(session, user_id, grade):
    """Mastered means the latest recorded result for the question is correct."""
    total = session.scalar(select(func.count()).select_from(Question).where(Question.grade == grade)) or 0
    entries = session.scalars(select(MistakeBook).where(MistakeBook.user_id == user_id)).all()
    by_question = {entry.question_id: entry for entry in entries}
    relevant = [entry for question_id, entry in by_question.items() if (question := session.get(Question, question_id)) is not None and question.grade == grade]
    mastered = sum(1 for entry in relevant if entry.mastered)
    needs_review = sum(1 for entry in relevant if entry.mistakes > 0 and not entry.mastered)
    return {'step': 'mastery', 'grade': grade, 'total': total, 'mastered': mastered, 'needs_review': needs_review, 'untouched': max(0, total - len(relevant))}


def mistake_book_state(session, user_id, grade, limit=20):
    entries = mistake_entries(session, user_id, grade, limit)
    total_open = session.scalar(select(func.count()).select_from(MistakeBook).where(MistakeBook.user_id == user_id, MistakeBook.mistakes > 0, MistakeBook.mastered.is_(False))) or 0
    return {'step': 'mistakes', 'grade': grade, 'entries': entries, 'total_open': total_open}
