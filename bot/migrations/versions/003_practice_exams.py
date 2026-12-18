"""Practice exams and score events.

Revision ID: 003
Revises: 002
"""
from alembic import op
import sqlalchemy as sa

revision = '003'
down_revision = '002'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('practice_exams', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False), sa.Column('mode', sa.String(16), nullable=False), sa.Column('started_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.Column('finished_at', sa.DateTime(timezone=True)), sa.Column('lives', sa.Integer(), nullable=False, server_default='3'), sa.Column('answered', sa.Integer(), nullable=False, server_default='0'), sa.Column('correct', sa.Integer(), nullable=False, server_default='0'), sa.Column('points', sa.Integer(), nullable=False, server_default='0'), sa.CheckConstraint("mode IN ('package', 'unlimited')", name='ck_practice_mode'), sa.CheckConstraint('lives BETWEEN 0 AND 3', name='ck_practice_lives'))
    op.create_index('ix_practice_exams_user_id', 'practice_exams', ['user_id'])
    op.create_index('ix_practice_exams_user_active', 'practice_exams', ['user_id', 'finished_at'])
    op.create_table('practice_snapshots', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('exam_id', sa.Integer(), sa.ForeignKey('practice_exams.id', ondelete='CASCADE'), nullable=False), sa.Column('question_id', sa.Integer(), sa.ForeignKey('questions.id', ondelete='RESTRICT'), nullable=False), sa.Column('position', sa.Integer(), nullable=False), sa.Column('question_text', sa.Text(), nullable=False), sa.UniqueConstraint('exam_id', 'position'), sa.CheckConstraint('position > 0', name='ck_practice_position'))
    op.create_index('ix_practice_snapshots_exam_id', 'practice_snapshots', ['exam_id'])
    op.create_table('practice_options', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('snapshot_id', sa.Integer(), sa.ForeignKey('practice_snapshots.id', ondelete='CASCADE'), nullable=False), sa.Column('position', sa.Integer(), nullable=False), sa.Column('text', sa.Text(), nullable=False), sa.Column('is_correct', sa.Boolean(), nullable=False), sa.UniqueConstraint('snapshot_id', 'position'), sa.CheckConstraint('position BETWEEN 1 AND 4', name='ck_practice_option_position'))
    op.create_index('ix_practice_options_snapshot_id', 'practice_options', ['snapshot_id'])
    op.create_table('practice_answers', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('exam_id', sa.Integer(), sa.ForeignKey('practice_exams.id', ondelete='CASCADE'), nullable=False), sa.Column('snapshot_id', sa.Integer(), sa.ForeignKey('practice_snapshots.id', ondelete='RESTRICT'), nullable=False), sa.Column('sequence', sa.Integer(), nullable=False), sa.Column('selected_position', sa.Integer(), nullable=False), sa.Column('answered_at', sa.DateTime(timezone=True), nullable=False), sa.UniqueConstraint('exam_id', 'sequence'), sa.CheckConstraint('selected_position BETWEEN 1 AND 4', name='ck_practice_answer_position'))
    op.create_index('ix_practice_answers_exam_id', 'practice_answers', ['exam_id'])
    op.create_table('score_events', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False), sa.Column('question_id', sa.Integer(), sa.ForeignKey('questions.id', ondelete='RESTRICT'), nullable=False), sa.Column('answer_id', sa.Integer(), sa.ForeignKey('practice_answers.id', ondelete='RESTRICT'), nullable=False, unique=True), sa.Column('tehran_date', sa.Date(), nullable=False), sa.UniqueConstraint('user_id', 'question_id', 'tehran_date', name='uq_score_user_question_day'))
    op.create_index('ix_score_events_user_day', 'score_events', ['user_id', 'tehran_date'])


def downgrade():
    for table in ('score_events', 'practice_answers', 'practice_options', 'practice_snapshots', 'practice_exams'):
        op.drop_table(table)
