from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AdminRole, Setting, SettingAudit

BRAND_KEYS = ('brand_name', 'welcome_text', 'support_username')
RULE_KEYS = ('unlimited_lives', 'review_size', 'leaderboard_size')
EDITABLE_KEYS = BRAND_KEYS + RULE_KEYS
PENDING_SETTING = {}
DEFAULTS = {'brand_name': 'شیمی راد', 'welcome_text': 'به شیمی راد خوش آمدید. نام خود را وارد کنید:', 'support_username': '', 'unlimited_lives': '3', 'review_size': '10', 'leaderboard_size': '10'}
KEY_NAMES = {'brand_name': 'نام برند', 'welcome_text': 'متن خوش‌آمد', 'support_username': 'پشتیبانی', 'unlimited_lives': 'جان نامحدود', 'review_size': 'اندازه مرور', 'leaderboard_size': 'اندازه جدول'}


def available_settings(session):
    rows = {row.key: row.value for row in session.scalars(select(Setting).where(Setting.key.in_(EDITABLE_KEYS))).all()}
    return [{'key': key, 'name': KEY_NAMES[key], 'value': rows.get(key, DEFAULTS[key])} for key in EDITABLE_KEYS]


def get_setting(session, key, default=None):
    row = session.get(Setting, key)
    if row is None:
        return DEFAULTS.get(key, default)
    return row.value


def get_int_setting(session, key):
    try:
        return int(get_setting(session, key))
    except (TypeError, ValueError):
        return int(DEFAULTS[key])


def validate_setting(key, value):
    if key not in EDITABLE_KEYS or not isinstance(value, str):
        return None
    text = value.strip()
    if key in BRAND_KEYS:
        if key == 'brand_name' and not 1 <= len(text) <= 60:
            return None
        if key == 'welcome_text' and not 1 <= len(text) <= 300:
            return None
        if key == 'support_username':
            clean = text[1:] if text.startswith('@') else text
            if text and (len(clean) > 32 or not clean.replace('_', '').isalnum()):
                return None
            return clean
        return text
    try:
        number = int(text)
    except ValueError:
        return None
    if key == 'unlimited_lives' and not 1 <= number <= 10:
        return None
    if key in ('review_size', 'leaderboard_size') and not 1 <= number <= 50:
        return None
    return str(number)


def update_setting(session, key, value, changed_by, now=None):
    """Validate, persist and audit one setting; rejects unknown keys and bad values."""
    now = now or datetime.now(timezone.utc)
    cleaned = validate_setting(key, value)
    if cleaned is None:
        return None
    row = session.get(Setting, key)
    old = row.value if row else None
    if old == cleaned:
        return row.value if row else cleaned
    if row is None:
        row = Setting(key=key, value=cleaned, updated_by=changed_by, updated_at=now)
        session.add(row)
    else:
        row.value = cleaned
        row.updated_by = changed_by
        row.updated_at = now
    session.add(SettingAudit(setting_key=key, old_value=old, new_value=cleaned, changed_by=changed_by, changed_at=now))
    session.flush()
    return cleaned


def audit_history(session, key=None, limit=20):
    query = select(SettingAudit).order_by(SettingAudit.id.desc()).limit(limit)
    if key is not None:
        query = query.where(SettingAudit.setting_key == key)
    return session.scalars(query).all()


def role_of(session, user_id):
    return session.scalar(select(AdminRole.role).where(AdminRole.user_id == user_id))


def list_admins(session):
    return session.scalars(select(AdminRole).order_by(AdminRole.id)).all()


def bootstrap_owner(session, user_id):
    """First ADMIN_IDS owner is recorded once; later grants need an existing owner or admin."""
    if session.scalar(select(AdminRole).where(AdminRole.user_id == user_id)):
        return False
    if session.scalar(select(AdminRole).where(AdminRole.role == 'owner')):
        return False
    session.add(AdminRole(user_id=user_id, role='owner', granted_by=user_id))
    session.flush()
    return True


def grant_admin(session, granter_id, target_id, role='admin', now=None):
    now = now or datetime.now(timezone.utc)
    granter = role_of(session, granter_id)
    if granter != 'owner' or role not in ('admin',):
        return None
    if granter_id == target_id or target_id <= 0:
        return None
    existing = session.scalar(select(AdminRole).where(AdminRole.user_id == target_id))
    if existing is not None:
        return None
    row = AdminRole(user_id=target_id, role=role, granted_by=granter_id, granted_at=now)
    session.add(row)
    session.flush()
    return row


def revoke_admin(session, granter_id, target_id):
    if role_of(session, granter_id) != 'owner' or granter_id == target_id:
        return False
    row = session.scalar(select(AdminRole).where(AdminRole.user_id == target_id))
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True
