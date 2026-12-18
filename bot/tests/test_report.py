"""Persian report image and PDF tests; PostgreSQL when TEST_DATABASE_URL is set."""
import os
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from shimirad.models import Base, Exam, ExamItem, ExamItemOption, Question, QuestionOption, User
from shimirad.practice_models import PracticeExam, PracticeOption, PracticeSnapshot
from shimirad.report import ACCENT, BACKGROUND, INK, SUCCESS, draw_report, duration_text, first_report_data, report_data, shape, write_report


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


def unfinished_exam(engine, start, total=2, mode='package'):
    """One exam with snapshots and no finish time, so it has no report yet."""
    with Session(engine) as session, session.begin():
        session.add(User(id=3, name='N', grade=10, avatar='x'))
        question = Question(grade=10, text='سؤال', options=[QuestionOption(position=number, text=f'گزینه {number}', is_correct=number == 1) for number in range(1, 5)])
        session.add(question)
        session.flush()
        exam = PracticeExam(user_id=3, mode=mode, started_at=start, lives=3)
        for position in range(1, total + 1):
            exam.snapshots.append(PracticeSnapshot(question_id=question.id, position=position, question_text='سؤال', options=[PracticeOption(position=number, text=f'گزینه {number}', is_correct=number == 1) for number in range(1, 5)]))
        session.add(exam)
        session.flush()
        return exam.id


def finish(engine, exam_id, finished_at, answered=2, correct=1, points=1):
    with Session(engine) as session, session.begin():
        exam = session.get(PracticeExam, exam_id)
        exam.finished_at = finished_at
        exam.answered, exam.correct, exam.points = answered, correct, points


def test_duration_counts_the_pause_until_the_finish(engine):
    start = datetime(2026, 5, 1, 6, 0, tzinfo=timezone.utc)
    exam_id = unfinished_exam(engine, start)
    finish(engine, exam_id, start + timedelta(hours=1, minutes=5, seconds=7))
    with Session(engine) as session:
        data = report_data(session, exam_id, brand='شیمی راد')
    assert data['duration_seconds'] == 3907
    assert data['duration_text'] == '01:05:07'
    assert ('مدت کل (شامل وقفه‌ها)', '01:05:07') in data['rows']
    assert data['started_local'] == '2026/05/01 09:30'
    assert data['finished_local'] == '2026/05/01 10:35'
    assert (data['mode_name'], data['correct'], data['answered'], data['total']) == ('بسته تمرینی', 1, 2, 2)
    assert duration_text(0) == '00:00:00'
    assert duration_text(-5) == '00:00:00'


def test_unfinished_exam_has_no_report(engine):
    start = datetime(2026, 5, 1, 6, 0, tzinfo=timezone.utc)
    exam_id = unfinished_exam(engine, start)
    with Session(engine) as session:
        assert report_data(session, exam_id) is None
        assert report_data(session, 999) is None


def test_card_uses_palette_and_writes_png_and_pdf(engine, tmp_path):
    start = datetime(2026, 5, 1, 6, 0, tzinfo=timezone.utc)
    exam_id = unfinished_exam(engine, start)
    finish(engine, exam_id, start + timedelta(minutes=12))
    with Session(engine) as session:
        data = report_data(session, exam_id)
    image = draw_report(data, size=(360, 480))
    colours = {colour for _, colour in image.getcolors(maxcolors=100000)}
    assert (247, 248, 250) in colours
    assert (23, 43, 77) in colours
    assert (76, 154, 255) in colours
    assert (12, 188, 141) in colours
    assert (BACKGROUND, INK, ACCENT, SUCCESS) == ('#F7F8FA', '#172B4D', '#4C9AFF', '#0CBC8D')
    files = write_report(data, tmp_path, name='r')
    assert os.path.getsize(files['image']) > 1000
    assert os.path.getsize(files['pdf']) > 1000
    with Image.open(files['image']) as saved:
        assert saved.size == (900, 1200)
    with open(files['pdf'], 'rb') as stream:
        assert stream.read(5) == b'%PDF-'


def test_unlimited_report_shows_remaining_lives(engine):
    start = datetime(2026, 5, 1, 6, 0, tzinfo=timezone.utc)
    exam_id = unfinished_exam(engine, start, mode='unlimited')
    finish(engine, exam_id, start + timedelta(minutes=3))
    with Session(engine) as session:
        data = report_data(session, exam_id)
    assert data['mode_name'] == 'نامحدود'
    assert ('جان باقی‌مانده', '3') in data['rows']


def test_first_exam_report_uses_its_own_finish_time_and_contacts(engine):
    start = datetime(2026, 5, 1, 6, 0, tzinfo=timezone.utc)
    with Session(engine) as session, session.begin():
        session.add(User(id=4, name='M', grade=10, avatar='x'))
        exam = Exam(user_id=4, started_at=start, finished_at=start + timedelta(minutes=41, seconds=30))
        exam.items = []
        for position, selected in ((1, 2), (2, None)):
            exam.items.append(ExamItem(position=position, question_text='سؤال', selected_position=selected, options=[ExamItemOption(position=number, text='گزینه', is_correct=number == 2) for number in range(1, 5)]))
        session.add(exam)
    with Session(engine) as session:
        assert first_report_data(session, 5) is None
        data = first_report_data(session, 4, brand='راد')
    assert (data['mode_name'], data['correct'], data['answered'], data['total']) == ('آزمون نخست', 1, 1, 2)
    assert data['duration_text'] == '00:41:30'
    assert ('مدت کل (شامل وقفه‌ها)', '00:41:30') in data['rows']
    assert data['finished_local'] == '2026/05/01 10:11'


def test_persian_text_is_shaped_for_drawing():
    assert shape('سلام') != 'سلام'
    assert ' ' in shape('مدت کل شامل وقفه‌ها')
