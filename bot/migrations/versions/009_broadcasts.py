"""Broadcast queue and per-recipient delivery status.

Revision ID: 009
Revises: 008
"""
from alembic import op
import sqlalchemy as sa

revision = '009'
down_revision = '008'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('broadcasts', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('admin_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False), sa.Column('text', sa.Text(), nullable=False), sa.Column('status', sa.String(16), nullable=False, server_default="'queued'"), sa.Column('total', sa.Integer(), nullable=False, server_default='0'), sa.Column('sent', sa.Integer(), nullable=False, server_default='0'), sa.Column('failed', sa.Integer(), nullable=False, server_default='0'), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.Column('started_at', sa.DateTime(timezone=True)), sa.Column('finished_at', sa.DateTime(timezone=True)), sa.CheckConstraint("status IN ('queued', 'sending', 'done', 'cancelled')", name='ck_broadcast_status'), sa.CheckConstraint('length(trim(text)) BETWEEN 1 AND 4096', name='ck_broadcast_text'), sa.CheckConstraint('total >= 0 AND sent >= 0 AND failed >= 0', name='ck_broadcast_counts'))
    op.create_index('ix_broadcasts_status_id', 'broadcasts', ['status', 'id'])
    op.create_table('broadcast_deliveries', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('broadcast_id', sa.Integer(), sa.ForeignKey('broadcasts.id', ondelete='CASCADE'), nullable=False), sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False), sa.Column('status', sa.String(16), nullable=False, server_default="'pending'"), sa.Column('error', sa.Text()), sa.Column('sent_at', sa.DateTime(timezone=True)), sa.UniqueConstraint('broadcast_id', 'user_id'), sa.CheckConstraint("status IN ('pending', 'sent', 'failed')", name='ck_delivery_status'))
    op.create_index('ix_broadcast_deliveries_broadcast_id', 'broadcast_deliveries', ['broadcast_id'])
    op.create_index('ix_broadcast_deliveries_broadcast_status', 'broadcast_deliveries', ['broadcast_id', 'status'])


def downgrade():
    op.drop_table('broadcast_deliveries')
    op.drop_table('broadcasts')
