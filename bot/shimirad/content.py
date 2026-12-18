"""Content management: chapters, questions, options, packages and CSV import.

Every import is previewed first: rows are validated one by one, and nothing is
written until the whole file is valid. Questions are matched by grade and text,
so re-importing a file updates the live question and its options in place.
Practice snapshots copy their own text and options, so an update never changes
an exam that was started before it.
"""
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .models import Chapter, Package, PackageQuestion, Question, QuestionOption

CSV_FIELDS = ['kind', 'grade', 'name', 'position', 'question', 'option1', 'option2', 'option3', 'option4', 'correct']
KINDS = ('chapter', 'question', 'package', 'package_question')
KIND_NAMES = {'chapter': 'فصل', 'question': 'سؤال', 'package': 'بسته', 'package_question': 'پیوند بسته'}
SAMPLE_PATH = Path(__file__).resolve().parent.parent / 'samples' / 'content.csv'
GRADES = (10, 11, 12)


def read_content_csv(path):
    """Read the whole file or raise ValueError naming the first bad row."""
    with open(path, encoding='utf-8-sig', newline='') as stream:
        reader = __import__('csv').DictReader(stream)
        if reader.fieldnames != CSV_FIELDS:
            raise ValueError('CSV columns must be: ' + ','.join(CSV_FIELDS))
        rows = []
        for number, raw in enumerate(reader, 2):
            if None in raw:
                raise ValueError(f'row {number}: extra value')
            rows.append({'number': number, **{field: (raw[field] or '').strip() for field in CSV_FIELDS}})
    if not rows:
        raise ValueError('CSV has no rows')
    return rows


def _number(text):
    if not text.isdigit():
        return None
    return int(text)


def parse_row(row):
    """Validate one row and return (item, error); item is plain data, not a model."""
    kind = row['kind']
    if kind not in KINDS:
        return None, 'نوع ردیف یکی از ' + '، '.join(KIND_NAMES.values()) + ' باشد'
    grade = _number(row['grade'])
    if grade not in GRADES:
        return None, 'پایه باید ۱۰، ۱۱ یا ۱۲ باشد'
    item = {'number': row['number'], 'kind': kind, 'grade': grade}
    if kind in ('chapter', 'package'):
        if not 1 <= len(row['name']) <= 200:
            return None, f'نام {"فصل" if kind == "chapter" else "بسته"} باید ۱ تا ۲۰۰ نویسه باشد'
        position = _number(row['position'])
        if position is None or position < 1:
            return None, 'شماره ترتیب باید عددی مثبت باشد'
        item.update(name=row['name'], position=position)
        return item, None
    if kind == 'question':
        if not 1 <= len(row['name']) <= 200:
            return None, 'نام فصل باید ۱ تا ۲۰۰ نویسه باشد'
        if not 1 <= len(row['question']) <= 2000:
            return None, 'متن سؤال باید ۱ تا ۲۰۰۰ نویسه باشد'
        options = [row[f'option{number}'] for number in range(1, 5)]
        if any(not 1 <= len(option) <= 500 for option in options):
            return None, 'هر گزینه باید ۱ تا ۵۰۰ نویسه باشد'
        if len({option for option in options}) != 4:
            return None, 'گزینه‌های یک سؤال باید یکتا باشند'
        correct = _number(row['correct'])
        if correct not in (1, 2, 3, 4):
            return None, 'شماره گزینه درست باید ۱ تا ۴ باشد'
        item.update(name=row['name'], question=row['question'], options=options, correct=correct)
        return item, None
    if not 1 <= len(row['name']) <= 200:
        return None, 'نام بسته باید ۱ تا ۲۰۰ نویسه باشد'
    if not 1 <= len(row['question']) <= 2000:
        return None, 'متن سؤال پیوند باید ۱ تا ۲۰۰۰ نویسه باشد'
    position = _number(row['position'])
    if position is None or position < 1:
        return None, 'شماره ترتیب در بسته باید عددی مثبت باشد'
    item.update(name=row['name'], question=row['question'], position=position)
    return item, None


def _next_position(used):
    return max(used, default=0) + 1


def plan_content(session, rows):
    """Validate every row against the file and the database, without writing.

    Returns the ordered items to apply, the row errors, and counts for the
    preview. Unknown chapters and packages of question and link rows are added.
    """
    chapters = {(chapter.grade, chapter.title): chapter for chapter in session.scalars(select(Chapter)).all()}
    packages = {(package.grade, package.name): package for package in session.scalars(select(Package)).all()}
    questions = {(question.grade, question.text): question for question in session.scalars(select(Question).where(Question.grade.in_(GRADES)).options(selectinload(Question.options))).all()}
    used_chapter_positions = {grade: {chapter.position for (value, _), chapter in chapters.items() if value == grade} for grade in GRADES}
    used_package_positions = {grade: {package.position for (value, _), package in packages.items() if value == grade} for grade in GRADES}
    planned = {'chapters': {}, 'packages': {}, 'questions': {}, 'links': {}}
    items, errors = [], []

    def chapter_item(grade, title, number):
        chapter = chapters.get((grade, title))
        if chapter is not None:
            return {'kind': 'chapter', 'grade': grade, 'name': title, 'chapter_id': chapter.id, 'action': 'skip'}
        if (grade, title) in planned['chapters']:
            return planned['chapters'][(grade, title)]
        position = _next_position(used_chapter_positions[grade])
        used_chapter_positions[grade].add(position)
        item = {'kind': 'chapter', 'grade': grade, 'name': title, 'position': position, 'number': number, 'action': 'create'}
        planned['chapters'][(grade, title)] = item
        items.append(item)
        return item

    def package_item(grade, name, number):
        package = packages.get((grade, name))
        if package is not None:
            return {'kind': 'package', 'grade': grade, 'name': name, 'package_id': package.id, 'action': 'skip'}
        if (grade, name) in planned['packages']:
            return planned['packages'][(grade, name)]
        position = _next_position(used_package_positions[grade])
        used_package_positions[grade].add(position)
        item = {'kind': 'package', 'grade': grade, 'name': name, 'position': position, 'number': number, 'action': 'create'}
        planned['packages'][(grade, name)] = item
        items.append(item)
        return item

    for row in rows:
        item, error = parse_row(row)
        if error is not None:
            errors.append({'number': row['number'], 'message': error})
            continue
        number = item['number']
        if item['kind'] == 'chapter':
            if (item['grade'], item['name']) in planned['chapters']:
                errors.append({'number': number, 'message': 'فصل تکراری در فایل'})
                continue
            chapter_item(item['grade'], item['name'], number)
            continue
        if item['kind'] == 'package':
            if (item['grade'], item['name']) in planned['packages']:
                errors.append({'number': number, 'message': 'بسته تکراری در فایل'})
                continue
            package_item(item['grade'], item['name'], number)
            continue
        if item['kind'] == 'question':
            key = (item['grade'], item['question'])
            if key in planned['questions']:
                errors.append({'number': number, 'message': 'سؤال تکراری در فایل'})
                continue
            chapter = chapter_item(item['grade'], item['name'], number)
            current = questions.get(key)
            wanted = [{'position': position, 'text': text, 'is_correct': position == item['correct']} for position, text in enumerate(item['options'], 1)]
            if current is None:
                planned_item = {'kind': 'question', 'grade': item['grade'], 'name': item['name'], 'question': item['question'], 'options': wanted, 'chapter_key': (item['grade'], item['name']), 'number': number, 'action': 'create'}
            else:
                existing = [{'position': option.position, 'text': option.text, 'is_correct': option.is_correct} for option in current.options]
                if existing == wanted and current.chapter_id is not None and chapter.get('chapter_id') == current.chapter_id:
                    continue
                planned_item = {'kind': 'question', 'grade': item['grade'], 'name': item['name'], 'question': item['question'], 'options': wanted, 'chapter_key': (item['grade'], item['name']), 'question_id': current.id, 'number': number, 'action': 'update'}
            planned['questions'][key] = planned_item
            items.append(planned_item)
            continue
        key = (item['grade'], item['question'])
        package = package_item(item['grade'], item['name'], number)
        current = questions.get(key)
        planned_question = planned['questions'].get(key)
        if current is None and planned_question is None:
            errors.append({'number': number, 'message': 'سؤال پیوند در فایل یا پایگاه داده نیست'})
            continue
        if key in planned['links']:
            errors.append({'number': number, 'message': 'پیوند تکراری در فایل'})
            continue
        if package.get('action') == 'skip' and current is not None:
            linked = session.scalar(select(PackageQuestion).where(PackageQuestion.package_id == package['package_id'], PackageQuestion.question_id == current.id))
            if linked is not None:
                continue
        planned_item = {'kind': 'package_question', 'grade': item['grade'], 'name': item['name'], 'question': item['question'], 'position': item['position'], 'package_key': (item['grade'], item['name']), 'number': number, 'action': 'link'}
        planned['links'][key] = planned_item
        items.append(planned_item)

    counts = {'chapter': 0, 'question': 0, 'package': 0, 'package_question': 0}
    for item in items:
        counts[item['kind']] += 1
    return {'items': items, 'errors': errors, 'summary': counts}


def preview_content(session, rows):
    plan = plan_content(session, rows)
    plan['ok'] = not plan['errors']
    return plan


def apply_content(session, rows):
    """Apply a whole file in one transaction; returns None while any row is invalid."""
    plan = plan_content(session, rows)
    if plan['errors']:
        return None
    made = {'chapter': 0, 'question': 0, 'package': 0, 'package_question': 0}
    chapters, packages, applied = {}, {}, {}
    for item in plan['items']:
        if item['kind'] == 'chapter':
            chapter = session.scalar(select(Chapter).where(Chapter.grade == item['grade'], Chapter.title == item['name']))
            if chapter is None:
                chapter = Chapter(grade=item['grade'], title=item['name'], position=item['position'])
                session.add(chapter)
                session.flush()
                made['chapter'] += 1
            chapters[(item['grade'], item['name'])] = chapter
        elif item['kind'] == 'package':
            package = session.scalar(select(Package).where(Package.grade == item['grade'], Package.name == item['name']))
            if package is None:
                package = Package(grade=item['grade'], name=item['name'], position=item['position'])
                session.add(package)
                session.flush()
                made['package'] += 1
            packages[(item['grade'], item['name'])] = package
    for item in plan['items']:
        if item['kind'] != 'question':
            continue
        chapter = chapters.get(item['chapter_key']) or session.scalar(select(Chapter).where(Chapter.grade == item['grade'], Chapter.title == item['name']))
        if chapter is None:
            return None
        question = session.get(Question, item['question_id']) if item.get('question_id') else None
        if question is None:
            question = Question(grade=item['grade'], text=item['question'], chapter_id=chapter.id, options=[QuestionOption(position=option['position'], text=option['text'], is_correct=option['is_correct']) for option in item['options']])
            session.add(question)
            session.flush()
            made['question'] += 1
        else:
            question.chapter_id = chapter.id
            for option, wanted in zip(sorted(question.options, key=lambda option: option.position), item['options']):
                option.text, option.is_correct = wanted['text'], wanted['is_correct']
        applied[(item['grade'], item['question'])] = question
    for item in plan['items']:
        if item['kind'] != 'package_question':
            continue
        package = packages.get(item['package_key']) or session.scalar(select(Package).where(Package.grade == item['grade'], Package.name == item['name']))
        question = applied.get((item['grade'], item['question']))
        if package is None or question is None:
            return None
        linked = session.scalar(select(PackageQuestion).where(PackageQuestion.package_id == package.id, PackageQuestion.question_id == question.id))
        if linked is None:
            session.add(PackageQuestion(package_id=package.id, question_id=question.id, position=item['position']))
            made['package_question'] += 1
    session.flush()
    return made


def content_overview(session):
    """One row per grade with the stored amount of each content kind."""
    chapters = dict(session.execute(select(Chapter.grade, func.count(Chapter.id)).group_by(Chapter.grade)).all())
    questions = dict(session.execute(select(Question.grade, func.count(Question.id)).group_by(Question.grade)).all())
    packages = dict(session.execute(select(Package.grade, func.count(Package.id)).group_by(Package.grade)).all())
    return [{'grade': grade, 'chapters': chapters.get(grade, 0), 'questions': questions.get(grade, 0), 'packages': packages.get(grade, 0)} for grade in GRADES]


def chapters_list(session, grade):
    rows = session.execute(select(Chapter, func.count(Question.id)).outerjoin(Question, Question.chapter_id == Chapter.id).where(Chapter.grade == grade).group_by(Chapter.id).order_by(Chapter.position)).all()
    return [{'id': chapter.id, 'name': chapter.title, 'position': chapter.position, 'questions': count} for chapter, count in rows]


def packages_list(session, grade):
    rows = session.execute(select(Package, func.count(PackageQuestion.id)).outerjoin(PackageQuestion, PackageQuestion.package_id == Package.id).where(Package.grade == grade).group_by(Package.id).order_by(Package.position)).all()
    return [{'id': package.id, 'name': package.name, 'active': package.active, 'questions': count} for package, count in rows]


def questions_list(session, grade, chapter_id=None, limit=20):
    query = select(Question).where(Question.grade == grade).order_by(Question.id).limit(limit)
    if chapter_id is not None:
        query = query.where(Question.chapter_id == chapter_id)
    return [{'id': question.id, 'text': question.text[:80]} for question in session.scalars(query).all()]


def delete_question(session, question_id):
    """Delete an unused question; one that an old exam snapshot points at stays."""
    question = session.get(Question, question_id)
    if question is None:
        return False
    from .practice_models import PracticeSnapshot

    if session.scalar(select(PracticeSnapshot).where(PracticeSnapshot.question_id == question_id)) is not None:
        return False
    for link in session.scalars(select(PackageQuestion).where(PackageQuestion.question_id == question_id)).all():
        session.delete(link)
    session.flush()
    session.delete(question)
    session.flush()
    return True


def delete_package(session, package_id):
    package = session.get(Package, package_id)
    if package is None:
        return False
    for link in session.scalars(select(PackageQuestion).where(PackageQuestion.package_id == package_id)).all():
        session.delete(link)
    session.flush()
    session.delete(package)
    session.flush()
    return True


def delete_chapter(session, chapter_id):
    """Only an empty chapter can go; its questions keep their content otherwise."""
    chapter = session.get(Chapter, chapter_id)
    if chapter is None:
        return False
    if session.scalar(select(Question).where(Question.chapter_id == chapter_id)) is not None:
        return False
    session.delete(chapter)
    session.flush()
    return True
