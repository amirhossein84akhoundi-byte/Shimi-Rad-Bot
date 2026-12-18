"""Mistake book and review exam mode.

Revision ID: 004
Revises: 003
"""
from alembic import op
import sqlalchemy as sa

revision = '004'
down_revision = '003'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('mistake_book', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False), sa.Column('question_id', sa.Integer(), sa.ForeignKey('questions.id', ondelete='RESTRICT'), nullable=False), sa.Column('mistakes', sa.Integer(), nullable=False, server_default='0'), sa.Column('corrects', sa.Integer(), nullable=False, server_default='0'), sa.Column('mastered', sa.Boolean(), nullable=False, server_default='false'), sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.Column('last_wrong_at', sa.DateTime(timezone=True)), sa.Column('last_correct_at', sa.DateTime(timezone=True)), sa.UniqueConstraint('user_id', 'question_id', name='uq_mistake_user_question'), sa.CheckConstraint('mistakes >= 0', name='ck_mistake_mistakes'), sa.CheckConstraint('corrects >= 0', name='ck_mistake_corrects'))
    op.create_index('ix_mistake_book_user_id', 'mistake_book', ['user_id'])
    op.create_index('ix_mistake_book_user_mastered', 'mistake_book', ['user_id', 'mastered'])
    op.drop_constraint('ck_practice_mode', 'practice_exams')
    op.create_check_constraint('ck_practice_mode', 'practice_exams', "mode IN ('package', 'unlimited', 'review')")


def downgrade():
    op.execute(sa.text("DELETE FROM score_events WHERE answer_id IN (SELECT a.id FROM practice_answers a JOIN practice_exams e ON e.id = a.exam_id WHERE e.mode = 'review')"))
    op.execute(sa.text("DELETE FROM practice_answers WHERE exam_id IN (SELECT id FROM practice_exams WHERE mode = 'review')"))
    op.execute(sa.text('DELETE FROM practice_options WHERE snapshot_id IN (SELECT s.id FROM practice_snapshots s JOIN practice_exams e ON e.id = s.exam_id WHERE e.mode = :mode)').bindparams(mode='review'))
    op.execute(sa.text("DELETE FROM practice_snapshots WHERE exam_id IN (SELECT id FROM practice_exams WHERE mode = 'review')"))
    op.execute(sa.text("DELETE FROM practice_exams WHERE mode = 'review'"))
    op.drop_constraint('ck_practice_mode', 'practice_exams')
    op.create_check_constraint('ck_practice_mode', 'practice_exams', "mode IN ('package', 'unlimited')")
    op.drop_table('mistake_book')
