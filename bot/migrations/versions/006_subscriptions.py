"""Plans, subscriptions and manual card-to-card payments.

Revision ID: 006
Revises: 005
"""
from alembic import op
import sqlalchemy as sa

revision = '006'
down_revision = '005'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('plans', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('name', sa.String(100), nullable=False), sa.Column('duration_days', sa.Integer(), nullable=False), sa.Column('price_toman', sa.Integer(), nullable=False), sa.Column('active', sa.Boolean(), nullable=False, server_default='true'), sa.CheckConstraint('duration_days > 0', name='ck_plan_duration'), sa.CheckConstraint('price_toman >= 0', name='ck_plan_price'))
    op.create_table('subscriptions', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False), sa.Column('plan_id', sa.Integer(), sa.ForeignKey('plans.id', ondelete='RESTRICT'), nullable=False), sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False), sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False), sa.CheckConstraint('ends_at > starts_at', name='ck_subscription_period'))
    op.create_index('ix_subscriptions_user_id', 'subscriptions', ['user_id'])
    op.create_table('payments', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False), sa.Column('plan_id', sa.Integer(), sa.ForeignKey('plans.id', ondelete='RESTRICT'), nullable=False), sa.Column('status', sa.String(16), nullable=False, server_default="'pending'"), sa.Column('receipt_text', sa.Text(), nullable=False), sa.Column('decided_by', sa.BigInteger()), sa.Column('decided_at', sa.DateTime(timezone=True)), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name='ck_payment_status'), sa.CheckConstraint('length(trim(receipt_text)) > 0', name='ck_payment_receipt'))
    op.create_index('ix_payments_user_id', 'payments', ['user_id'])


def downgrade():
    for table in ('payments', 'subscriptions', 'plans'):
        op.drop_table(table)
