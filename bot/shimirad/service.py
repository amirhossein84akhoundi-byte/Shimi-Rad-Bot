from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .models import Exam, ExamItem, ExamItemOption, Question, User, UserContact
from .review import record_initial_exam

AVATARS = ('⚗️', '🧪', '🔬', '🧬')
TEHRAN = ZoneInfo('Asia/Tehran')
SESSION_TTL = timedelta(hours=12)
SESSION_KINDS = ('receipt', 'reminder_time', 'setting', 'admin_grant', 'export_range', 'broadcast_text', 'content_rows')


def avatar_choices(session):
    """Active avatars from the avatar table, falling back to the built-in four."""
    from .models import Avatar

    rows = session.query(Avatar).filter(Avatar.active.is_(True)).order_by(Avatar.position, Avatar.id).all()
    return [(row.code, row.label) for row in rows] or [(code, '') for code in AVATARS]


def set_session(engine, user_id, kind, data=None, now=None):
    """Remember the prompt this user is answering; survives a bot restart."""
    from .models import UserSession

    if kind not in SESSION_KINDS:
        raise ValueError('kind')
    now = now or datetime.now(timezone.utc)
    with Session(engine) as session, session.begin():
        row = session.get(UserSession, user_id)
        if row is None:
            session.add(UserSession(user_id=user_id, kind=kind, data=data, updated_at=now))
        else:
            row.kind, row.data, row.updated_at = kind, data, now
        session.flush()


def take_session(engine, user_id, kind=None, now=None):
    """Read (and expire) the pending prompt; only fresh ones are honoured."""
    from .models import UserSession

    now = now or datetime.now(timezone.utc)
    with Session(engine) as session, session.begin():
        row = session.get(UserSession, user_id, with_for_update=True)
        if row is None:
            return None
        updated = row.updated_at
        if updated is not None and updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        stale = updated is not None and (now - updated) > SESSION_TTL
        if stale or (kind is not None and row.kind != kind):
            return None
        pending = {'kind': row.kind, 'data': row.data}
        session.delete(row)
        return pending


def peek_session(engine, user_id, now=None):
    """The fresh pending prompt of this user without consuming it, or None."""
    from .models import UserSession

    now = now or datetime.now(timezone.utc)
    with Session(engine) as session:
        row = session.get(UserSession, user_id)
        if row is None:
            return None
        updated = row.updated_at
        if updated is not None and updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        if updated is not None and (now - updated) > SESSION_TTL:
            return None
        return {'kind': row.kind, 'data': row.data}


def clear_session(engine, user_id):
    from .models import UserSession

    with Session(engine) as session, session.begin():
        row = session.get(UserSession, user_id)
        if row is not None:
            session.delete(row)


def progress(engine, user_id, text=None, answer=None, contact=None):
    """Update and return the current persisted step, under a per-user row lock."""
    with Session(engine) as session, session.begin():
        # PostgreSQL serializes concurrent updates, including the first /start.
        from sqlalchemy.dialects.postgresql import insert
        session.execute(insert(User).values(id=user_id).on_conflict_do_nothing(index_elements=['id']))
        user = session.scalar(select(User).where(User.id == user_id).with_for_update())
        if not user.name:
            if text and 1 <= len(text.strip()) <= 100 and not text.startswith('/'):
                user.name = text.strip()
                text = None
            else:
                return {'step': 'name'}
        if not user.grade:
            if text in ('10', '11', '12'):
                user.grade = int(text)
            else:
                return {'step': 'grade'}
            text = None
        if not user.avatar:
            code = avatar_code_in(session, text)
            if code is not None:
                user.avatar = code
                just_registered = True
            else:
                return {'step': 'avatar', 'avatars': avatar_choices(session)}
        else:
            just_registered = False
        exam = session.scalar(select(Exam).where(Exam.user_id == user_id).options(selectinload(Exam.items).selectinload(ExamItem.options)))
        if exam is None:
            questions = session.scalars(select(Question).where(Question.grade == user.grade).order_by(func.random()).limit(10).options(selectinload(Question.options))).all()
            if len(questions) != 10 or any(len(q.options) != 4 or sum(o.is_correct for o in q.options) != 1 for q in questions):
                return {'step': 'waiting'}
            exam = Exam(user_id=user_id, items=[ExamItem(position=i, question_id=q.id, question_text=q.text, options=[ExamItemOption(position=o.position, text=o.text, is_correct=o.is_correct) for o in q.options]) for i, q in enumerate(questions, 1)])
            session.add(exam)
            session.flush()
        if exam.finished_at is not None:
            return completed(session, user_id, exam, contact)
        current = next((item for item in exam.items if item.selected_position is None), None)
        if answer and current:
            item_id, selected = answer
            if current.id == item_id and selected in [option.position for option in current.options]:
                current.selected_position = selected
                current = next((item for item in exam.items if item.selected_position is None), None)
                if current is None:
                    exam.finished_at = datetime.now(timezone.utc)
                    record_initial_exam(session, user_id, exam.items, exam.finished_at)
                    return completed(session, user_id, exam, contact)
        if current is None:
            raise RuntimeError('unfinished exam without unanswered questions')
        return {'step': 'question', 'id': current.id, 'position': current.position, 'text': current.question_text, 'options': [(o.position, o.text) for o in current.options], 'just_registered': just_registered}


def avatar_code_in(session, text):
    """Stored avatar code for a button text (its emoji or its label), or None."""
    if not text:
        return None
    from .models import Avatar

    row = session.query(Avatar).filter(Avatar.active.is_(True), (Avatar.code == text) | (Avatar.label == text)).first()
    if row is not None:
        return row.code
    return text if text in AVATARS else None


def completed(session, user_id, exam, contact=None):
    saved = session.get(UserContact, user_id)
    invalid_contact = False
    if contact is not None and saved is None:
        contact_user_id, phone = contact
        if contact_user_id == user_id and isinstance(phone, str) and 0 < len(phone.strip()) <= 32:
            session.add(UserContact(user_id=user_id, phone_number=phone.strip()))
            saved = True
        else:
            invalid_contact = True
    state = result(exam)
    state.update(has_contact=bool(saved), invalid_contact=invalid_contact)
    return state


def free_package(engine, user_id, index=0):
    """Browse the user's grade's imported questions, only after the first exam."""
    with Session(engine) as session:
        user = session.get(User, user_id)
        exam = session.scalar(select(Exam).where(Exam.user_id == user_id))
        if not user or not exam or not exam.finished_at:
            return None
        questions = session.scalars(select(Question).where(Question.grade == user.grade).order_by(Question.id).options(selectinload(Question.options))).all()
        if not questions:
            return {'step': 'package_empty'}
        index = max(0, min(index, len(questions) - 1))
        question = questions[index]
        return {'step': 'package', 'index': index, 'total': len(questions), 'text': question.text,
                'options': [(option.position, option.text, option.is_correct) for option in question.options]}


def result(exam):
    score = sum(any(o.position == item.selected_position and o.is_correct for o in item.options) for item in exam.items)
    seconds = max(0, int((exam.finished_at - exam.started_at).total_seconds()))
    return {'step': 'result', 'score': score, 'seconds': seconds, 'finished_local': exam.finished_at.astimezone(TEHRAN).strftime('%Y/%m/%d %H:%M')}
