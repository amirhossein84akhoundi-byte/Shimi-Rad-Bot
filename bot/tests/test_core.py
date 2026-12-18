from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from shimirad.import_questions import read_questions
from shimirad.service import result


def test_csv_accepts_quoted_content(tmp_path):
    path = tmp_path / 'questions.csv'
    path.write_text('grade,question,option1,option2,option3,option4,correct\n10,"a,b",one,two,three,four,3\n', encoding='utf8')
    assert read_questions(path) == [(10, 'a,b', ['one', 'two', 'three', 'four'], 3)]


@pytest.mark.parametrize('row', ['9,q,a,b,c,d,1', '10,q,a,b,c,d,5', '10,q,a,b,,d,1', '10,q,a,b,c,d,1,extra'])
def test_csv_rejects_invalid_rows(tmp_path, row):
    path = tmp_path / 'questions.csv'
    path.write_text('grade,question,option1,option2,option3,option4,correct\n' + row + '\n', encoding='utf8')
    with pytest.raises(ValueError, match='row 2'):
        read_questions(path)


def test_result_includes_breaks_and_tehran_time():
    start = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
    option = SimpleNamespace(position=2, is_correct=True)
    item = SimpleNamespace(selected_position=2, options=[option])
    exam = SimpleNamespace(started_at=start, finished_at=start + timedelta(hours=2, seconds=7), items=[item])
    assert result(exam) == {'step': 'result', 'score': 1, 'seconds': 7207, 'finished_local': '2025/01/01 05:30'}
