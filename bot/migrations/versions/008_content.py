"""Chapters, packages and package questions.

Revision ID: 008
Revises: 007
"""
from alembic import op
import sqlalchemy as sa

revision = '008'
down_revision = '007'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('chapters', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('grade', sa.Integer(), nullable=False), sa.Column('title', sa.String(200), nullable=False), sa.Column('position', sa.Integer(), nullable=False, server_default='1'), sa.UniqueConstraint('grade', 'title'), sa.UniqueConstraint('grade', 'position'), sa.CheckConstraint('grade IN (10, 11, 12)', name='ck_chapter_grade'), sa.CheckConstraint('position > 0', name='ck_chapter_position'))
    op.create_index('ix_chapters_grade', 'chapters', ['grade'])
    op.create_table('packages', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('grade', sa.Integer(), nullable=False), sa.Column('name', sa.String(200), nullable=False), sa.Column('position', sa.Integer(), nullable=False, server_default='1'), sa.Column('active', sa.Boolean(), nullable=False, server_default='true'), sa.UniqueConstraint('grade', 'name'), sa.UniqueConstraint('grade', 'position'), sa.CheckConstraint('grade IN (10, 11, 12)', name='ck_package_grade'), sa.CheckConstraint('position > 0', name='ck_package_position'))
    op.create_index('ix_packages_grade', 'packages', ['grade'])
    op.add_column('questions', sa.Column('chapter_id', sa.Integer(), sa.ForeignKey('chapters.id', ondelete='SET NULL')))
    op.create_index('ix_questions_chapter_id', 'questions', ['chapter_id'])
    op.create_table('package_questions', sa.Column('id', sa.Integer(), primary_key=True), sa.Column('package_id', sa.Integer(), sa.ForeignKey('packages.id', ondelete='CASCADE'), nullable=False), sa.Column('question_id', sa.Integer(), sa.ForeignKey('questions.id', ondelete='CASCADE'), nullable=False), sa.Column('position', sa.Integer(), nullable=False), sa.UniqueConstraint('package_id', 'position'), sa.UniqueConstraint('package_id', 'question_id'), sa.CheckConstraint('position > 0', name='ck_package_question_position'))
    op.create_index('ix_package_questions_package_id', 'package_questions', ['package_id'])
    op.create_index('ix_package_questions_question_id', 'package_questions', ['question_id'])


def downgrade():
    op.drop_table('package_questions')
    op.drop_index('ix_questions_chapter_id', 'questions')
    op.drop_column('questions', 'chapter_id')
    for table in ('packages', 'chapters'):
        op.drop_table(table)
