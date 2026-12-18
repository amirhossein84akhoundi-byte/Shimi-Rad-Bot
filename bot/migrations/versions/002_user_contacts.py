"""Store a user's shared Telegram contact.

Revision ID: 002
Revises: 001
"""
from alembic import op
import sqlalchemy as sa

revision = '002'
down_revision = '001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'user_contacts',
        sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('phone_number', sa.String(32), nullable=False),
        sa.Column('shared_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint('length(trim(phone_number)) > 0', name='ck_contact_phone_not_empty'),
    )


def downgrade():
    op.drop_table('user_contacts')
