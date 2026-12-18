"""Admin roles, settings and settings audit.

Revision ID: 007
Revises: 006
"""
from alembic import op
import sqlalchemy as sa

revision = '007'
down_revision = '006'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('admin_roles', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('user_id', sa.BigInteger(), nullable=False, unique=True), sa.Column('role', sa.String(16), nullable=False, server_default="'admin'"), sa.Column('granted_by', sa.BigInteger()), sa.Column('granted_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.CheckConstraint("role IN ('owner', 'admin')", name='ck_admin_role'))
    op.create_index('ix_admin_roles_user_id', 'admin_roles', ['user_id'])
    op.create_table('settings', sa.Column('key', sa.String(64), primary_key=True), sa.Column('value', sa.Text(), nullable=False), sa.Column('updated_by', sa.BigInteger()), sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_table('settings_audit', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('setting_key', sa.String(64), nullable=False), sa.Column('new_value', sa.Text(), nullable=False), sa.Column('old_value', sa.Text()), sa.Column('changed_by', sa.BigInteger(), nullable=False), sa.Column('changed_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index('ix_settings_audit_setting_key', 'settings_audit', ['setting_key'])
    op.create_index('ix_settings_audit_changed_by', 'settings_audit', ['changed_by'])


def downgrade():
    for table in ('settings_audit', 'settings', 'admin_roles'):
        op.drop_table(table)
