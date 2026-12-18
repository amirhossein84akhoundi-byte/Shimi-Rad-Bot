from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .models import Question
from .practice_models import PracticeAnswer, PracticeExam, PracticeOption, PracticeSnapshot, ScoreEvent
from .review import REVIEW_SIZE, record_answer
from .service import TEHRAN


def load_bank(session, grade):
    """Return valid questions in stable order; the caller decides ordering and recycling."""
    return [question for question in session.scalars(select(Question).where(Question.grade == grade).order_by(Question.id).options(selectinload(Question.options))).all() if len(question.options) == 4 and sum(option.is_correct for option in question.options) == 1]


def start_practice(engine, user_id, grade, mode, only_question_ids=None):
    """Start a package, unlimited or review exam. Review consumes only the given ids."""
    if mode not in ('package', 'unlimited', 'review'):
        raise ValueError('mode')
    with Session(engine) as session, session.begin():
        active = session.scalar(select(PracticeExam).where(PracticeExam.user_id == user_id, PracticeExam.finished_at.is_(None)).options(selectinload(PracticeExam.snapshots).selectinload(PracticeSnapshot.options)))
        if active is not None:
            return practice_state(session, active)
        if grade not in (10, 11, 12):
            return {'step': 'practice_unavailable'}
        by_id = {question.id: question for question in load_bank(session, grade)}
        if mode == 'review':
            questions = [by_id[question_id] for question_id in (only_question_ids or []) if question_id in by_id]
        else:
            questions = list(by_id.values())
        if not questions:
            return {'step': 'practice_unavailable'}
        exam = PracticeExam(user_id=user_id, mode=mode)
        session.add(exam)
        session.flush()
        append_snapshots(session, exam, questions)
        exam_snapshot = session.scalar(select(PracticeExam).where(PracticeExam.id == exam.id).options(selectinload(PracticeExam.snapshots).selectinload(PracticeSnapshot.options)))
        return practice_state(session, exam_snapshot)


def answer_practice(engine, user_id, snapshot_id, selected_position, answered_at=None):
    """Grade one answer by snapshot only. Only a wrong unlimited answer costs one life.

    Timeouts never finish an exam and package mode has no lives; the only ways to
    finish are answering every package question or losing all three unlimited lives.
    A correct duplicate of the same original question records the answer but no point,
    enforced by the (user, question, Tehran day) database constraint.
    """
    if selected_position not in (1, 2, 3, 4):
        with Session(engine) as session:
            exam = session.scalar(select(PracticeExam).where(PracticeExam.user_id == user_id, PracticeExam.finished_at.is_(None)).options(selectinload(PracticeExam.snapshots).selectinload(PracticeSnapshot.options)))
            return practice_state(session, exam) if exam else {'step': 'practice_none'}
    answered_at = answered_at or datetime.now(timezone.utc)
    with Session(engine) as session, session.begin():
        exam = session.scalar(select(PracticeExam).where(PracticeExam.user_id == user_id, PracticeExam.finished_at.is_(None)).options(selectinload(PracticeExam.snapshots).selectinload(PracticeSnapshot.options)))
        if exam is None:
            return {'step': 'practice_none'}
        current = exam.snapshots[exam.answered] if exam.answered < len(exam.snapshots) else None
        if current is None or current.id != snapshot_id:
            return practice_state(session, exam)
        exam.answered += 1
        answer = PracticeAnswer(exam_id=exam.id, snapshot_id=current.id, sequence=exam.answered, selected_position=selected_position, answered_at=answered_at)
        session.add(answer)
        session.flush()
        correct = any(option.position == selected_position and option.is_correct for option in current.options)
        record_answer(session, user_id, current.question_id, correct, answered_at)
        if correct:
            exam.correct += 1
            try:
                with session.begin_nested():
                    session.add(ScoreEvent(user_id=user_id, question_id=current.question_id, answer_id=answer.id, tehran_date=answered_at.astimezone(TEHRAN).date()))
                    exam.points += 1
            except IntegrityError:
                pass
        elif exam.mode == 'unlimited':
            exam.lives = max(0, exam.lives - 1)
        session.flush()
        if exam.mode in ('package', 'review') and exam.answered >= len(exam.snapshots):
            exam.finished_at = answered_at
        elif exam.mode == 'unlimited' and exam.lives <= 0:
            exam.finished_at = answered_at
        elif exam.mode == 'unlimited' and exam.answered >= len(exam.snapshots):
            append_snapshots(session, exam, load_bank(session, grade_of(session, exam)), shuffle_seed=len(exam.snapshots))
        return practice_state(session, exam)


def grade_of(session, exam):
    first = session.get(Question, exam.snapshots[0].question_id)
    return first.grade if first else None


def start_review(engine, user_id, grade, size=REVIEW_SIZE):
    """Start a review exam from unmastered mistakes; no lives and no time limit."""
    from .review import mistake_entries

    if size <= 0:
        raise ValueError('size')
    with Session(engine) as session:
        entries = mistake_entries(session, user_id, grade, limit=size)
    if not entries:
        return {'step': 'review_empty'}
    return start_practice(engine, user_id, grade, 'review', only_question_ids=[entry['question_id'] for entry in entries])


def append_snapshots(session, exam, questions, shuffle_seed=None):
    """Copy immutable text and options for one pass through the given questions."""
    import random

    if not questions:
        raise ValueError('empty bank')
    ordered = list(questions)
    if shuffle_seed is not None:
        random.Random((exam.user_id, shuffle_seed)).shuffle(ordered)
    offset = len(exam.snapshots)
    for index, question in enumerate(ordered, offset + 1):
        exam.snapshots.append(PracticeSnapshot(question_id=question.id, position=index, question_text=question.text, options=[PracticeOption(position=option.position, text=option.text, is_correct=option.is_correct) for option in question.options]))
    session.flush()


def practice_state(session, exam):
    now = datetime.now(timezone.utc)
    started = exam.started_at if exam.started_at.tzinfo else exam.started_at.replace(tzinfo=timezone.utc)
    seconds = max(0, int((now - started).total_seconds()))
    current = None
    if exam.finished_at is None and exam.answered < len(exam.snapshots):
        snapshot = exam.snapshots[exam.answered]
        current = {'id': snapshot.id, 'position': snapshot.position, 'text': snapshot.question_text, 'options': [(option.position, option.text) for option in snapshot.options]}
    return {'step': 'practice_question' if current else 'practice_result' if exam.finished_at else 'practice_none', 'exam_id': exam.id, 'mode': exam.mode, 'lives': exam.lives, 'answered': exam.answered, 'correct': exam.correct, 'points': exam.points, 'seconds': seconds, 'finished': exam.finished_at is not None, 'finished_local': exam.finished_at.astimezone(TEHRAN).strftime('%Y/%m/%d %H:%M') if exam.finished_at else None, 'current': current}
