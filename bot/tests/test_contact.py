from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from shimirad.service import completed


class SessionStub:
    def __init__(self, saved=None):
        self.saved = saved
        self.added = []

    def get(self, model, user_id):
        return self.saved

    def add(self, record):
        self.added.append(record)


def exam():
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    return SimpleNamespace(started_at=now, finished_at=now, items=[])


@pytest.mark.parametrize('contact', [(456, '+989123456789'), (None, '+989123456789'), (123, ''), (123, 'x' * 33)])
def test_rejects_other_or_invalid_contact(contact):
    session = SessionStub()
    state = completed(session, 123, exam(), contact)
    assert state['invalid_contact'] and not state['has_contact']
    assert not session.added


def test_stores_only_matching_contact_and_resumes():
    session = SessionStub()
    state = completed(session, 123, exam(), (123, ' +989123456789 '))
    assert state['has_contact'] and not state['invalid_contact']
    assert session.added[0].phone_number == '+989123456789'
    resumed = SessionStub(saved=session.added[0])
    assert completed(resumed, 123, exam())['has_contact']
    assert completed(resumed, 123, exam(), (456, 'wrong'))['has_contact']
    assert not resumed.added
