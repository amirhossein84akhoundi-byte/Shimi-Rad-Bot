"""Daily practice reminders: settings and per-user jobs.

Revision ID: 010
Revises: 009
"""
from alembic import op
import sqlalchemy as sa

revision = '010'
down_revision = '009'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('reminder_configs', sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True), sa.Column('enabled', sa.Boolean(), nullable=False, server_default='false'), sa.Column('hour', sa.Integer(), nullable=False, server_default='20'), sa.Column('minute', sa.Integer(), nullable=False, server_default='0'), sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.CheckConstraint('hour BETWEEN 0 AND 23', name='ck_reminder_hour'), sa.CheckConstraint('minute BETWEEN 0 AND 59', name='ck_reminder_minute'))
    op.create_table('reminder_jobs', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False), sa.Column('tehran_date', sa.Date(), nullable=False), sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=False), sa.Column('status', sa.String(16), nullable=False, server_default='pending'), sa.Column('error', sa.Text()), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.Column('claimed_at', sa.DateTime(timezone=True)), sa.Column('sent_at', sa.DateTime(timezone=True)), sa.UniqueConstraint('user_id', 'tehran_date', name='uq_reminder_user_day'), sa.CheckConstraint("status IN ('pending', 'sending', 'sent', 'failed')", name='ck_reminder_job_status'))
    op.create_index('ix_reminder_jobs_user_id', 'reminder_jobs', ['user_id'])
    op.create_index('ix_reminder_jobs_status_id', 'reminder_jobs', ['status', 'id'])


def downgrade():
    op.drop_table('reminder_jobs')
    op.drop_table('reminder_configs')
