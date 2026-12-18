"""CSV export of stored results for an admin.

Each export is read-only: it selects the rows whose stored instant falls inside a
range of Tehran days and writes them to a UTF-8 CSV file (with a byte-order mark so
spreadsheet apps read the Persian text correctly). Nothing is written to the
database; an export only reads.
"""
import csv
import io
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .models import Exam, ExamItem, Payment, Plan, User, UserContact
from .practice_models import PracticeExam, ScoreEvent
from .service import TEHRAN

KINDS = ('users', 'exams', 'scores', 'payments')
KIND_NAMES = {'users': 'کاربران', 'exams': 'آزمون‌ها', 'scores': 'امتیازها', 'payments': 'پرداخت‌ها'}
MAX_DAYS = 366


def to_local(value):
    if value is None:
        return None
    if getattr(value, 'tzinfo', None) is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(TEHRAN)


def stamp(value):
    local_value = to_local(value)
    return local_value.strftime('%Y/%m/%d %H:%M') if local_value else ''


def parse_range(text, today=None):
    """Read `YYYY-MM-DD..YYYY-MM-DD`, `YYYY-MM-DD YYYY-MM-DD` or one day.

    Returns (first_day, last_day) as Tehran dates, or None when the text is not a
    valid, ordered range of at most MAX_DAYS days.
    """
    if not isinstance(text, str):
        return None
    cleaned = text.strip().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹', '0123456789'))
    cleaned = cleaned.replace('تا', '..').replace('—', '..')
    parts = [part.strip() for part in cleaned.replace('..', ' ').split() if part.strip()]
    if len(parts) == 1:
        parts = parts * 2
    if len(parts) != 2:
        return None
    try:
        first, last = (date.fromisoformat(part) for part in parts)
    except ValueError:
        return None
    if last < first or (last - first).days + 1 > MAX_DAYS:
        return None
    return first, last


def day_bounds(first, last):
    """UTC instants covering the first Tehran day up to the end of the last one."""
    start = datetime.combine(first, time(0, 0), tzinfo=TEHRAN).astimezone(timezone.utc)
    end = datetime.combine(last + timedelta(days=1), time(0, 0), tzinfo=TEHRAN).astimezone(timezone.utc)
    return start, end


def describe_range(first, last, today=None):
    days = (last - first).days + 1
    return f"از {first.isoformat()} تا {last.isoformat()} ({days} روز، وقت تهران)"


def default_range(today=None):
    last = today or datetime.now(timezone.utc).astimezone(TEHRAN).date()
    return last - timedelta(days=6), last


def _users(session, first, last):
    """Every stored user; the range marks who registered inside it.

    Users are not per-day events, so the file lists all of them and says whether
    each one's membership falls inside the chosen Tehran days.
    """
    start, end = day_bounds(first, last)
    header = ['شناسه تلگرام', 'نام', 'پایه', 'آواتار', 'شماره تماس', 'عضویت', 'عضویت در بازه']
    contacts = {contact.user_id: contact.phone_number for contact in session.scalars(select(UserContact)).all()}
    body = []
    for user in session.scalars(select(User).order_by(User.id)).all():
        joined = to_local(user.created_at)
        inside = bool(joined and start <= joined < end)
        body.append([user.id, user.name or '', user.grade or '', user.avatar or '', contacts.get(user.id, ''), stamp(user.created_at), 'بله' if inside else 'خیر'])
    return header, body


def _exams(session, first, last):
    start, end = day_bounds(first, last)
    header = ['نوع', 'شناسه آزمون', 'کاربر', 'حالت', 'شروع', 'پایان', 'پاسخ‌ها', 'درست', 'امتیاز', 'جان', 'مدت (ثانیه)']
    body = []
    for exam in session.scalars(select(PracticeExam).where(PracticeExam.started_at >= start, PracticeExam.started_at < end).order_by(PracticeExam.started_at, PracticeExam.id)).all():
        finished = to_local(exam.finished_at)
        started = to_local(exam.started_at)
        seconds = int((finished - started).total_seconds()) if finished and started else ''
        body.append(['تمرینی', exam.id, exam.user_id, exam.mode, stamp(exam.started_at), stamp(exam.finished_at), exam.answered, exam.correct, exam.points, exam.lives, seconds])
    for exam in session.scalars(select(Exam).where(Exam.started_at >= start, Exam.started_at < end).options(selectinload(Exam.items).selectinload(ExamItem.options))).all():
        finished = to_local(exam.finished_at)
        started = to_local(exam.started_at)
        correct = sum(1 for item in exam.items if any(option.position == item.selected_position and option.is_correct for option in item.options)) if finished else ''
        body.append(['نخست', exam.id, exam.user_id, 'first', stamp(exam.started_at), stamp(exam.finished_at), sum(1 for item in exam.items if item.selected_position is not None), correct, correct, '', int((finished - started).total_seconds()) if finished and started else ''])
    return header, body


def _scores(session, first, last):
    days = [first + timedelta(days=offset) for offset in range((last - first).days + 1)]
    header = ['روز تهران', 'کاربر', 'سؤال', 'شناسه پاسخ']
    body = [[event.tehran_date.isoformat(), event.user_id, event.question_id, event.answer_id] for event in session.scalars(select(ScoreEvent).where(ScoreEvent.tehran_date.in_(days)).order_by(ScoreEvent.tehran_date, ScoreEvent.id)).all()]
    return header, body


def _payments(session, first, last):
    start, end = day_bounds(first, last)
    plans = {plan.id: plan.name for plan in session.scalars(select(Plan)).all()}
    header = ['شناسه', 'کاربر', 'طرح', 'وضعیت', 'رسید', 'ثبت', 'بررسی‌کننده', 'زمان بررسی']
    body = [[payment.id, payment.user_id, plans.get(payment.plan_id, f'طرح {payment.plan_id}'), payment.status, payment.receipt_text, stamp(payment.created_at), payment.decided_by or '', stamp(payment.decided_at)] for payment in session.scalars(select(Payment).where(Payment.created_at >= start, Payment.created_at < end).order_by(Payment.created_at, Payment.id)).all()]
    return header, body


BUILDERS = {'users': _users, 'exams': _exams, 'scores': _scores, 'payments': _payments}


def export_rows(session, kind, first, last):
    """Header and rows of one export; read-only, newest data at call time."""
    if kind not in KINDS:
        raise ValueError('kind')
    if last < first:
        raise ValueError('range')
    return BUILDERS[kind](session, first, last)


def csv_bytes(header, rows):
    """UTF-8 CSV with a byte-order mark, so spreadsheet apps keep Persian text."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator='\n')
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue().encode('utf-8-sig')


def export_file(session, kind, first, last):
    """Filename and content of one export, ready to send."""
    header, rows = export_rows(session, kind, first, last)
    return {'filename': f'{kind}-{first.isoformat()}-{last.isoformat()}.csv', 'content': csv_bytes(header, rows), 'rows': len(rows), 'kind_name': KIND_NAMES[kind], 'range': describe_range(first, last)}
