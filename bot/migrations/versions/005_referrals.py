"""Referrals without rewards.

Revision ID: 005
Revises: 004
"""
from alembic import op
import sqlalchemy as sa

revision = '005'
down_revision = '004'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('referrals', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('referrer_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False), sa.Column('referred_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False, unique=True), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.CheckConstraint('referrer_id <> referred_id', name='ck_referral_not_self'))
    op.create_index('ix_referrals_referrer_id', 'referrals', ['referrer_id'])


def downgrade():
    op.drop_table('referrals')
