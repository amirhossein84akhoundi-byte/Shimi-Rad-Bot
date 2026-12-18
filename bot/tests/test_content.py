"""Content management and CSV import tests; PostgreSQL when TEST_DATABASE_URL is set."""
import os

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from shimirad.content import SAMPLE_PATH, apply_content, chapters_list, content_overview, delete_chapter, delete_package, delete_question, packages_list, preview_content, questions_list, read_content_csv
from shimirad.models import Base, Chapter, Package, PackageQuestion, Question, User
from shimirad.practice import start_practice
from shimirad.practice_models import PracticeSnapshot


@pytest.fixture
def engine():
    from shimirad import admin, billing, practice_models  # noqa: F401 — register every table with Base.metadata
    url = os.getenv('TEST_DATABASE_URL') or 'sqlite://'
    engine = create_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


HEADER = ['kind', 'grade', 'name', 'position', 'question', 'option1', 'option2', 'option3', 'option4', 'correct']


def rows_of(*rows):
    path = SAMPLE_PATH.parent / 'tmp-test-content.csv'
    path.write_text('\n'.join([','.join(HEADER)] + [','.join(row) for row in rows]) + '\n', encoding='utf-8')
    try:
        return read_content_csv(path)
    finally:
        path.unlink()


def chapter_row(grade, name, position):
    return ['chapter', str(grade), name, str(position), '', '', '', '', '', '']


def package_row(grade, name, position):
    return ['package', str(grade), name, str(position), '', '', '', '', '', '']


def question_row(grade, chapter_name, text, options, correct):
    return ['question', str(grade), chapter_name, '', text, *options, str(correct)]


def link_row(grade, package_name, position, text):
    return ['package_question', str(grade), package_name, str(position), text, '', '', '', '', '']


def test_sample_csv_previews_clean_and_apply_is_idempotent(engine):
    rows = read_content_csv(SAMPLE_PATH)
    with Session(engine) as session:
        plan = preview_content(session, rows)
        assert plan['errors'] == []
        assert plan['ok'] is True
        assert plan['summary'] == {'chapter': 4, 'question': 4, 'package': 3, 'package_question': 4}
    with Session(engine) as session, session.begin():
        assert apply_content(session, rows) == {'chapter': 4, 'question': 4, 'package': 3, 'package_question': 4}
        assert content_overview(session) == [{'grade': 10, 'chapters': 2, 'questions': 2, 'packages': 1}, {'grade': 11, 'chapters': 1, 'questions': 1, 'packages': 1}, {'grade': 12, 'chapters': 1, 'questions': 1, 'packages': 1}]
        assert [entry['name'] for entry in chapters_list(session, 10)] == ['ساختار اتم', 'پیوند شیمیایی']
        assert [entry['questions'] for entry in chapters_list(session, 10)] == [1, 1]
        assert [(entry['name'], entry['questions']) for entry in packages_list(session, 10)] == [('بسته فصل ساختار اتم', 2)]
        assert len(questions_list(session, 10)) == 2
    with Session(engine) as session, session.begin():
        assert apply_content(session, rows) == {'chapter': 0, 'question': 0, 'package': 0, 'package_question': 0}


def test_row_errors_block_the_whole_file(engine):
    rows = rows_of(['chapter', '13', 'فصل', '1', '', '', '', '', '', ''], ['chapter', '10', '', '1', '', '', '', '', '', ''], question_row(10, 'فصل', 'متن', ['یک', 'دو', 'سه', 'چهار'], 5), link_row(10, 'بسته', 1, 'سؤال ناموجود'))
    with Session(engine) as session:
        plan = preview_content(session, rows)
        assert plan['ok'] is False
        assert [error['number'] for error in plan['errors']] == [2, 3, 4, 5]
        assert 'پایه' in plan['errors'][0]['message']
        assert 'گزینه درست' in plan['errors'][2]['message']
    with Session(engine) as session, session.begin():
        assert apply_content(session, rows) is None
    with Session(engine) as session:
        assert session.scalars(select(Chapter)).all() == []


def test_import_updates_live_question_without_touching_snapshots(engine):
    first = rows_of(chapter_row(10, 'فصل یک', 1), question_row(10, 'فصل یک', 'متن اصلی', ['الف', 'ب', 'ج', 'د'], 2))
    with Session(engine) as session, session.begin():
        session.add(User(id=9, name='N', grade=10, avatar='x'))
        assert apply_content(session, first) == {'chapter': 1, 'question': 1, 'package': 0, 'package_question': 0}
    assert start_practice(engine, 9, 10, 'package')['current']['text'] == 'متن اصلی'
    changed = rows_of(question_row(10, 'فصل یک', 'متن اصلی', ['تازه', 'ب', 'ج', 'د'], 1))
    with Session(engine) as session:
        plan = preview_content(session, changed)
        assert [(item['kind'], item['action']) for item in plan['items']] == [('question', 'update')]
    with Session(engine) as session, session.begin():
        assert apply_content(session, changed) == {'chapter': 0, 'question': 0, 'package': 0, 'package_question': 0}
        live = session.scalar(select(Question).where(Question.text == 'متن اصلی'))
        assert [option.text for option in live.options] == ['تازه', 'ب', 'ج', 'د']
        assert [option.is_correct for option in live.options] == [True, False, False, False]
        snapshot = session.scalars(select(PracticeSnapshot)).one()
        assert [option.text for option in snapshot.options] == ['الف', 'ب', 'ج', 'د']
        assert [option.is_correct for option in snapshot.options] == [False, True, False, False]


def test_management_lists_and_deletes_only_unused_content(engine):
    rows = rows_of(chapter_row(10, 'فصل یک', 1), chapter_row(10, 'فصل خالی', 2), chapter_row(12, 'فصل ۱۲', 1), question_row(10, 'فصل یک', 'متن', ['الف', 'ب', 'ج', 'د'], 1), question_row(10, 'فصل یک', 'دیگری', ['الف', 'ب', 'ج', 'د'], 1), question_row(12, 'فصل ۱۲', 'سؤال آزاد', ['الف', 'ب', 'ج', 'د'], 1), package_row(10, 'بسته یک', 1), link_row(10, 'بسته یک', 1, 'متن'))
    with Session(engine) as session, session.begin():
        session.add(User(id=5, name='N', grade=10, avatar='x'))
        apply_content(session, rows)
    assert start_practice(engine, 5, 10, 'package')['step'] == 'practice_question'
    with Session(engine) as session, session.begin():
        used = session.scalar(select(Question).where(Question.text == 'متن'))
        spare = session.scalar(select(Question).where(Question.text == 'دیگری'))
        free = session.scalar(select(Question).where(Question.text == 'سؤال آزاد'))
        full = session.scalar(select(Chapter).where(Chapter.title == 'فصل یک'))
        empty = session.scalar(select(Chapter).where(Chapter.title == 'فصل خالی'))
        twelfth = session.scalar(select(Chapter).where(Chapter.title == 'فصل ۱۲'))
        assert delete_question(session, used.id) is False
        assert delete_question(session, spare.id) is False
        assert delete_chapter(session, full.id) is False
        assert delete_question(session, free.id) is True
        assert delete_chapter(session, twelfth.id) is True
        assert delete_chapter(session, empty.id) is True
        assert [entry['questions'] for entry in chapters_list(session, 10)] == [2]
        package = session.scalars(select(Package)).one()
        assert delete_package(session, package.id) is True
        assert session.scalars(select(PackageQuestion)).all() == []
        assert packages_list(session, 10) == []
