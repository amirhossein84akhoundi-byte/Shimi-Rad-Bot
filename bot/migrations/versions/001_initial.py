"""Initial quiz tables.

Revision ID: 001
Revises:
"""
from alembic import op
import sqlalchemy as sa

revision = '001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('users', sa.Column('id', sa.BigInteger(), primary_key=True), sa.Column('name', sa.String(100)), sa.Column('grade', sa.Integer()), sa.Column('avatar', sa.String(16)), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.CheckConstraint('grade IN (10, 11, 12)', name='ck_user_grade'))
    op.create_table('questions', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('grade', sa.Integer(), nullable=False), sa.Column('text', sa.Text(), nullable=False), sa.CheckConstraint('grade IN (10, 11, 12)', name='ck_question_grade'))
    op.create_index('ix_questions_grade', 'questions', ['grade'])
    op.create_table('question_options', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('question_id', sa.Integer(), sa.ForeignKey('questions.id', ondelete='CASCADE'), nullable=False), sa.Column('position', sa.Integer(), nullable=False), sa.Column('text', sa.Text(), nullable=False), sa.Column('is_correct', sa.Boolean(), nullable=False), sa.UniqueConstraint('question_id', 'position'), sa.CheckConstraint('position BETWEEN 1 AND 4', name='ck_option_position'))
    op.create_index('ix_question_options_question_id', 'question_options', ['question_id'])
    op.create_table('exams', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False, unique=True), sa.Column('started_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.Column('finished_at', sa.DateTime(timezone=True)))
    op.create_table('exam_items', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('exam_id', sa.Integer(), sa.ForeignKey('exams.id', ondelete='CASCADE'), nullable=False), sa.Column('position', sa.Integer(), nullable=False), sa.Column('question_text', sa.Text(), nullable=False), sa.Column('selected_position', sa.Integer()), sa.UniqueConstraint('exam_id', 'position'), sa.CheckConstraint('position BETWEEN 1 AND 10', name='ck_item_position'), sa.CheckConstraint('selected_position BETWEEN 1 AND 4', name='ck_selected_position'))
    op.create_index('ix_exam_items_exam_id', 'exam_items', ['exam_id'])
    op.create_table('exam_item_options', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('item_id', sa.Integer(), sa.ForeignKey('exam_items.id', ondelete='CASCADE'), nullable=False), sa.Column('position', sa.Integer(), nullable=False), sa.Column('text', sa.Text(), nullable=False), sa.Column('is_correct', sa.Boolean(), nullable=False), sa.UniqueConstraint('item_id', 'position'), sa.CheckConstraint('position BETWEEN 1 AND 4', name='ck_item_option_position'))
    op.create_index('ix_exam_item_options_item_id', 'exam_item_options', ['item_id'])


def downgrade():
    for table in ('exam_item_options', 'exam_items', 'exams', 'question_options', 'questions', 'users'):
        op.drop_table(table)
