"""Admin CSV exports: read-only files for a Tehran date range."""
import os
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from shimirad.export import KINDS, MAX_DAYS, csv_bytes, day_bounds, default_range, describe_range, export_file, export_rows, parse_range
from shimirad.models import Base, Exam, ExamItem, ExamItemOption, Payment, Plan, User, UserContact
from shimirad.practice_models import PracticeAnswer, PracticeExam, PracticeOption, PracticeSnapshot, ScoreEvent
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


def seed(engine):
    """Two users, a finished practice exam with one correct answer, a payment and its plan."""
    day = datetime(2026, 5, 5, 9, 0, tzinfo=timezone.utc)  # 12:30 Tehran
    with Session(engine) as session, session.begin():
        session.add_all([User(id=91, name='سارا', grade=10, avatar='🧪', created_at=day), User(id=92, name='علی', grade=11, avatar='⚗️', created_at=day - timedelta(days=40))])
        session.add(UserContact(user_id=91, phone_number='+989120000001', shared_at=day))
        session.add(Plan(id=1, name='ماهانه', duration_days=30, price_toman=99000, active=True))
        question = __import__('shimirad.models', fromlist=['Question']).Question(grade=10, text='q', options=[__import__('shimirad.models', fromlist=['QuestionOption']).QuestionOption(position=number, text=f'o{number}', is_correct=number == 1) for number in range(1, 5)])
        session.add(question)
        session.flush()
        exam = PracticeExam(user_id=91, mode='package', started_at=day, finished_at=day + timedelta(minutes=11), lives=3, answered=2, correct=1, points=1)
        exam.snapshots.append(PracticeSnapshot(question_id=question.id, position=1, question_text='q', options=[PracticeOption(position=number, text=f'o{number}', is_correct=number == 1) for number in range(1, 5)]))
        session.add(exam)
        session.flush()
        answer = PracticeAnswer(exam_id=exam.id, snapshot_id=exam.snapshots[0].id, sequence=1, selected_position=1, answered_at=day)
        session.add(answer)
        session.flush()
        session.add(ScoreEvent(user_id=91, question_id=question.id, answer_id=answer.id, tehran_date=day.astimezone(TEHRAN).date()))
        session.add(Payment(user_id=91, plan_id=1, status='approved', receipt_text='رسید ۱۲۳', created_at=day))
        legacy = Exam(user_id=92, started_at=day, finished_at=day + timedelta(minutes=5))
        legacy.items.append(ExamItem(position=1, question_text='old', selected_position=2, options=[ExamItemOption(position=number, text='o', is_correct=number == 2) for number in range(1, 5)]))
        session.add(legacy)


def test_range_parsing_accepts_tehran_dates_and_rejects_bad_input():
    assert parse_range('2026-05-01..2026-05-07') == (date(2026, 5, 1), date(2026, 5, 7))
    assert parse_range('2026-05-01 2026-05-03') == (date(2026, 5, 1), date(2026, 5, 3))
    assert parse_range('۲۰۲۶-۰۵-۰۲ تا ۲۰۲۶-۰۵-۰۴') == (date(2026, 5, 2), date(2026, 5, 4))
    assert parse_range('2026-05-02') == (date(2026, 5, 2), date(2026, 5, 2))
    assert parse_range('2026-05-05..2026-05-01') is None
    assert parse_range('soon') is None
    assert parse_range('2026-05-01..2028-05-01') is None
    assert parse_range(None) is None
    start, end = day_bounds(date(2026, 5, 1), date(2026, 5, 1))
    assert start == datetime(2026, 4, 30, 20, 30, tzinfo=timezone.utc)
    assert end == datetime(2026, 5, 1, 20, 30, tzinfo=timezone.utc)
    assert default_range(date(2026, 5, 7)) == (date(2026, 5, 1), date(2026, 5, 7))
    assert describe_range(date(2026, 5, 1), date(2026, 5, 7)) == 'از 2026-05-01 تا 2026-05-07 (7 روز، وقت تهران)'


def test_exports_cover_the_chosen_days_and_leave_data_untouched(engine):
    seed(engine)
    first, last = date(2026, 5, 5), date(2026, 5, 5)
    with Session(engine) as session:
        before = {model.__tablename__: session.scalar(select(func.count()).select_from(model)) for model in (User, UserContact, PracticeExam, PracticeAnswer, ScoreEvent, Payment, Exam)}
        users_header, users = export_rows(session, 'users', first, last)
        exams_header, exams = export_rows(session, 'exams', first, last)
        scores_header, scores = export_rows(session, 'scores', first, last)
        payments_header, payments = export_rows(session, 'payments', first, last)
        after = {model.__tablename__: session.scalar(select(func.count()).select_from(model)) for model in (User, UserContact, PracticeExam, PracticeAnswer, ScoreEvent, Payment, Exam)}
    assert before == after
    assert len(users) == 2 and users[0][5] == '2026/05/05 12:30'
    assert [row[6] for row in users] == ['بله', 'خیر']
    assert users[0][4] == '+989120000001'
    assert ('سارا' in users[0]) and exams_header[1] == 'شناسه آزمون'
    kinds = sorted((row[0], row[3]) for row in exams)
    assert kinds == [('تمرینی', 'package'), ('نخست', 'first')]
    practice = next(row for row in exams if row[0] == 'تمرینی')
    assert practice[7] == 1 and practice[10] == 660
    legacy = next(row for row in exams if row[0] == 'نخست')
    assert (legacy[2], legacy[7], legacy[8]) == (92, 1, 1)
    assert scores == [['2026-05-05', 91, 1, 1]]
    assert payments[0][3] == 'approved' and payments[0][2] == 'ماهانه'


def test_other_ranges_leave_rows_out(engine):
    seed(engine)
    with Session(engine) as session:
        empty = export_rows(session, 'exams', date(2026, 6, 1), date(2026, 6, 7))
        assert empty[1] == []
        assert export_rows(session, 'scores', date(2026, 6, 1), date(2026, 6, 7))[1] == []
        assert export_rows(session, 'payments', date(2026, 4, 1), date(2026, 4, 2))[1] == []
        # Users are always listed, but the range column tells who registered inside it.
        assert all(row[6] == 'خیر' for row in export_rows(session, 'users', date(2026, 6, 1), date(2026, 6, 7))[1])
    with pytest.raises(ValueError):
        with Session(engine) as session:
            export_rows(session, 'unknown', date(2026, 5, 1), date(2026, 5, 2))


def test_csv_file_has_a_bom_persian_columns_and_a_name(engine):
    seed(engine)
    days = date(2026, 5, 1), date(2026, 5, 7)
    with Session(engine) as session:
        first = export_file(session, 'payments', *days)
        content = first['content']
        assert content.startswith(b'\xef\xbb\xbf')
        text = content.decode('utf-8-sig')
        assert text.splitlines()[0].startswith('شناسه,کاربر,طرح')
        assert 'ماهانه' in text and 'approved' in text
        assert (first['filename'], first['rows'], first['kind_name']) == ('payments-2026-05-01-2026-05-07.csv', 1, 'پرداخت‌ها')
    assert csv_bytes(['a'], []) == b'\xef\xbb\xbfa\n'


def test_every_kind_has_a_builder():
    assert sorted(KINDS) == ['exams', 'payments', 'scores', 'users']
    assert MAX_DAYS >= 31
