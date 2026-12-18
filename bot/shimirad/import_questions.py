import csv
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from .models import Question, QuestionOption
import os


def read_questions(path):
    with open(path, encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        fields = ['grade', 'question', 'option1', 'option2', 'option3', 'option4', 'correct']
        if reader.fieldnames != fields:
            raise ValueError('CSV columns must be: ' + ','.join(fields))
        rows = []
        for number, row in enumerate(reader, 2):
            try:
                if None in row or any(not row.get(k, '').strip() for k in fields):
                    raise ValueError('missing or extra value')
                grade, correct = int(row['grade']), int(row['correct'])
                if grade not in (10, 11, 12) or correct not in (1, 2, 3, 4):
                    raise ValueError('invalid grade or correct option')
                rows.append((grade, row['question'].strip(), [row[f'option{i}'].strip() for i in range(1, 5)], correct))
            except (ValueError, AttributeError) as exc:
                raise ValueError(f'row {number}: {exc}') from exc
        if not rows:
            raise ValueError('CSV has no questions')
        return rows


def main():
    if len(sys.argv) != 2:
        raise SystemExit('usage: python -m shimirad.import_questions questions.csv')
    rows = read_questions(sys.argv[1])
    engine = create_engine(os.environ['DATABASE_URL'])
    with Session(engine) as session, session.begin():
        for grade, text, options, correct in rows:
            session.add(Question(grade=grade, text=text, options=[QuestionOption(position=i, text=value, is_correct=i == correct) for i, value in enumerate(options, 1)]))
    print(f'Imported {len(rows)} questions')


if __name__ == '__main__':
    main()
