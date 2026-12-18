"""Close the gaps against the approved schema and fix the first exam's scoring.

* `exam_items.question_id` lets the registration exam record score events and
  mistake-book entries by identity instead of matching question text.
* `avatars` makes the avatar choices data instead of a hard-coded tuple.
* `user_sessions` keeps a pending prompt per user, so a bot restart in the middle
  of "send me the receipt" no longer loses the conversation.
* `jobs` is the durable queue the worker drains, with attempts and a lease time,
  so a broadcast left mid-send by a killed worker is retried instead of stuck.

Revision ID: 011
Revises: 010
"""
from alembic import op
import sqlalchemy as sa

revision = '011'
down_revision = '010'
branch_labels = None
depends_on = None

DEFAULT_AVATARS = [('⚗️', 'آزمایشگاه', 1), ('🧪', 'لوله آزمایش', 2), ('🔬', 'میکروسکوپ', 3), ('🧬', 'دی‌ان‌ای', 4)]


def upgrade():
    op.add_column('exam_items', sa.Column('question_id', sa.Integer(), sa.ForeignKey('questions.id', ondelete='SET NULL')))
    op.create_index('ix_exam_items_question_id', 'exam_items', ['question_id'])
    # Backfill by exact text, which is how the first exams were matched before.
    op.execute(sa.text('UPDATE exam_items SET question_id = q.id FROM (SELECT DISTINCT ON (text) id, text FROM questions ORDER BY text, id) AS q WHERE exam_items.question_id IS NULL AND exam_items.question_text = q.text'))

    op.create_table(
        'avatars',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(16), nullable=False, unique=True),
        sa.Column('label', sa.String(60), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('active', sa.Boolean(), nullable=False, server_default='true'),
        sa.CheckConstraint('length(trim(code)) > 0', name='ck_avatar_code'),
        sa.CheckConstraint('position > 0', name='ck_avatar_position'),
    )
    avatars = sa.table('avatars', sa.column('code', sa.String), sa.column('label', sa.String), sa.column('position', sa.Integer), sa.column('active', sa.Boolean))
    op.bulk_insert(avatars, [{'code': code, 'label': label, 'position': position, 'active': True} for code, label, position in DEFAULT_AVATARS])

    op.create_table(
        'user_sessions',
        sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('kind', sa.String(32), nullable=False),
        sa.Column('data', sa.Text()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint('length(trim(kind)) > 0', name='ck_session_kind'),
    )

    op.create_table(
        'jobs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('kind', sa.String(32), nullable=False),
        sa.Column('ref_id', sa.Integer()),
        sa.Column('status', sa.String(16), nullable=False, server_default='queued'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('error', sa.Text()),
        sa.Column('run_after', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('started_at', sa.DateTime(timezone=True)),
        sa.Column('finished_at', sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('broadcast', 'reminder')", name='ck_job_kind'),
        sa.CheckConstraint("status IN ('queued', 'running', 'done', 'failed', 'cancelled')", name='ck_job_status'),
        sa.CheckConstraint('attempts >= 0', name='ck_job_attempts'),
    )
    op.create_index('ix_jobs_status_run_after', 'jobs', ['status', 'run_after'])
    op.create_index('ix_jobs_kind_ref', 'jobs', ['kind', 'ref_id'])

    # A point can now come from the registration exam too, so a score event names
    # either a practice answer or a first-exam item, never both. The daily unique
    # key on (user, question, Tehran day) is unchanged.
    op.add_column('score_events', sa.Column('exam_item_id', sa.Integer(), sa.ForeignKey('exam_items.id', ondelete='CASCADE')))
    op.alter_column('score_events', 'answer_id', existing_type=sa.Integer(), nullable=True)
    op.create_index('ix_score_events_exam_item_id', 'score_events', ['exam_item_id'])
    op.create_check_constraint('ck_score_source', 'score_events', "(answer_id IS NOT NULL AND exam_item_id IS NULL) OR (answer_id IS NULL AND exam_item_id IS NOT NULL)")


def downgrade():
    op.drop_constraint('ck_score_source', 'score_events')
    op.execute(sa.text('DELETE FROM score_events WHERE exam_item_id IS NOT NULL'))
    op.drop_index('ix_score_events_exam_item_id', 'score_events')
    op.drop_column('score_events', 'exam_item_id')
    op.alter_column('score_events', 'answer_id', existing_type=sa.Integer(), nullable=False)
    for table in ('jobs', 'user_sessions', 'avatars'):
        op.drop_table(table)
    op.drop_index('ix_exam_items_question_id', 'exam_items')
    op.drop_column('exam_items', 'question_id')
