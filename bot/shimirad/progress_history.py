from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .models import Exam, ExamItem, Referral, User
from .practice_models import PracticeAnswer, PracticeExam, PracticeSnapshot, ScoreEvent
from .service import TEHRAN

LEADERBOARD_SIZE = 10
HISTORY_SIZE = 10


def tehran_today(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(TEHRAN).date()


def score_totals(session, users, day=None):
    """Total points per user from score events, optionally limited to one Tehran day."""
    query = select(ScoreEvent.user_id, func.count(ScoreEvent.id)).group_by(ScoreEvent.user_id)
    if day is not None:
        query = query.where(ScoreEvent.tehran_date == day)
    totals = dict(session.execute(query).all())
    return {user_id: totals.get(user_id, 0) for user_id in users}


def leaderboard(session, day=None, limit=LEADERBOARD_SIZE):
    """Top users by score-event points; one selected row per score event.

    Names come from users when available, otherwise fall back to the Telegram id.
    """
    query = select(ScoreEvent.user_id, func.count(ScoreEvent.id).label('points')).group_by(ScoreEvent.user_id).order_by(func.count(ScoreEvent.id).desc(), ScoreEvent.user_id.asc()).limit(limit)
    if day is not None:
        query = query.where(ScoreEvent.tehran_date == day)
    rows = session.execute(query).all()
    users = {user.id: user for user in session.scalars(select(User).where(User.id.in_([row[0] for row in rows]))).all()} if rows else {}
    return [{'user_id': user_id, 'points': points, 'name': users[user_id].name if user_id in users and users[user_id].name else f'کاربر {user_id}'} for user_id, points in rows]


def user_rank(session, user_id, day=None):
    """Rank of one user inside the same ordered leaderboard (1-based, competition style)."""
    query = select(ScoreEvent.user_id, func.count(ScoreEvent.id).label('points')).group_by(ScoreEvent.user_id).order_by(func.count(ScoreEvent.id).desc(), ScoreEvent.user_id.asc())
    if day is not None:
        query = query.where(ScoreEvent.tehran_date == day)
    ordered = session.execute(query).all()
    for position, (candidate, _) in enumerate(ordered, 1):
        if candidate == user_id:
            return position
    return None


def exam_history(session, user_id, limit=HISTORY_SIZE):
    """Finished and open exams, newest first: legacy 10-question exam plus practice exams."""
    entries = []
    legacy = session.scalar(select(Exam).where(Exam.user_id == user_id).options(selectinload(Exam.items).selectinload(ExamItem.options)))
    if legacy is not None:
        finished = legacy.finished_at is not None
        entries.append({'kind': 'first', 'exam_id': legacy.id, 'mode': 'first', 'started_at': legacy.started_at, 'finished_at': legacy.finished_at, 'finished': finished, 'score': sum(any(option.position == item.selected_position and option.is_correct for option in item.options) for item in legacy.items) if finished else None, 'answered': sum(item.selected_position is not None for item in legacy.items), 'total': len(legacy.items)})
    for exam in session.scalars(select(PracticeExam).where(PracticeExam.user_id == user_id).order_by(PracticeExam.started_at.desc(), PracticeExam.id.desc()).limit(limit).options(selectinload(PracticeExam.snapshots))).all():
        entries.append({'kind': 'practice', 'exam_id': exam.id, 'mode': exam.mode, 'started_at': exam.started_at, 'finished_at': exam.finished_at, 'finished': exam.finished_at is not None, 'score': exam.points, 'answered': exam.answered, 'total': len(exam.snapshots)})
    entries.sort(key=lambda entry: (entry['started_at'], entry['exam_id']), reverse=True)
    return entries[:limit]


def score_history(session, user_id, limit=HISTORY_SIZE):
    """Most recent point-earning answers with Tehran dates."""
    rows = session.scalars(select(ScoreEvent).where(ScoreEvent.user_id == user_id).order_by(ScoreEvent.id.desc()).limit(limit)).all()
    answers = {answer.id: answer for answer in session.scalars(select(PracticeAnswer).where(PracticeAnswer.id.in_([row.answer_id for row in rows]))).all()} if rows else {}
    history = []
    for event in rows:
        answer = answers.get(event.answer_id)
        mode = session.scalar(select(PracticeExam.mode).where(PracticeExam.id == answer.exam_id)) if answer else None
        history.append({'tehran_date': event.tehran_date, 'question_id': event.question_id, 'mode': mode, 'answered_at': answer.answered_at if answer else None})
    return history


def register_referral(session, referrer_id, referred_id, at=None):
    """Record who invited whom once; self-referrals and duplicates are ignored, no rewards."""
    at = at or datetime.now(timezone.utc)
    if referrer_id == referred_id:
        return None
    if session.get(User, referrer_id) is None or session.get(User, referred_id) is None:
        return None
    if session.scalar(select(Referral).where(Referral.referred_id == referred_id)):
        return None
    referral = Referral(referrer_id=referrer_id, referred_id=referred_id, created_at=at)
    session.add(referral)
    session.flush()
    return referral


def referral_state(session, user_id, bot_username=None):
    """Invite link plus counts; rewards stay disabled by design."""
    invited = session.scalar(select(func.count()).select_from(Referral).where(Referral.referrer_id == user_id)) or 0
    referred = session.scalar(select(Referral).where(Referral.referred_id == user_id))
    link = f'https://t.me/{bot_username}?start=ref_{user_id}' if bot_username else None
    return {'step': 'referral', 'invites': invited, 'referred_by': referred.referrer_id if referred else None, 'link': link, 'reward': None}
