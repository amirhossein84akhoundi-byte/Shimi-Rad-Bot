"""Admin roles, settings and audit history."""
import os

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from shimirad import admin as admin_module
from shimirad.admin import audit_history, available_settings, bootstrap_owner, get_int_setting, grant_admin, list_admins, revoke_admin, role_of, update_setting
from shimirad.models import AdminRole, Base, Setting


@pytest.fixture
def engine():
    url = os.getenv('TEST_DATABASE_URL') or 'sqlite://'
    engine = create_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_bootstrap_grant_revoke_and_audit(engine):
    with Session(engine) as session, session.begin():
        assert bootstrap_owner(session, 1)
        assert not bootstrap_owner(session, 1)
        assert not bootstrap_owner(session, 2)
        assert grant_admin(session, 1, 2, role='admin') is not None
        assert grant_admin(session, 1, 3, role='owner') is None
        assert grant_admin(session, 2, 3) is None
        assert [row.user_id for row in list_admins(session)] == [1, 2]
        assert role_of(session, 2) == 'admin'
        assert revoke_admin(session, 1, 2)
        assert not revoke_admin(session, 1, 1)
        assert not revoke_admin(session, 2, 1)
        assert update_setting(session, 'brand_name', 'شیمی', changed_by=1) == 'شیمی'
        assert update_setting(session, 'brand_name', 'شیمی', changed_by=1) == 'شیمی'
        assert update_setting(session, 'brand_name', '', changed_by=1) is None
        assert update_setting(session, 'unknown', 'x', changed_by=1) is None
        assert update_setting(session, 'unlimited_lives', '0', changed_by=1) is None
        assert update_setting(session, 'unlimited_lives', '5', changed_by=1) == '5'
        assert update_setting(session, 'support_username', '@help_bot', changed_by=1) == 'help_bot'
        assert update_setting(session, 'support_username', 'bad name', changed_by=1) is None
    with Session(engine) as session:
        assert get_int_setting(session, 'unlimited_lives') == 5
        assert available_settings(session)[0]['value'] == 'شیمی'
        assert session.scalar(select(Setting).where(Setting.key == 'brand_name')).updated_by == 1
        entries = audit_history(session)
        assert [(entry.setting_key, entry.old_value, entry.new_value, entry.changed_by) for entry in entries] == [('support_username', None, 'help_bot', 1), ('unlimited_lives', None, '5', 1), ('brand_name', None, 'شیمی', 1)]
        assert [entry.setting_key for entry in audit_history(session, key='brand_name')] == ['brand_name']
