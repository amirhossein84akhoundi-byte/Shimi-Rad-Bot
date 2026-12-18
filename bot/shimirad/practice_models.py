from datetime import date, datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .models import Base, Question


class MistakeBook(Base):
    __tablename__ = 'mistake_book'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id'), nullable=False, index=True)
    question_id: Mapped[int] = mapped_column(ForeignKey('questions.id', ondelete='RESTRICT'), nullable=False)
    mistakes: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    corrects: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    mastered: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default='false')
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_wrong_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_correct_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint('user_id', 'question_id', name='uq_mistake_user_question'),
        CheckConstraint('mistakes >= 0', name='ck_mistake_mistakes'),
        CheckConstraint('corrects >= 0', name='ck_mistake_corrects'),
        Index('ix_mistake_book_user_mastered', 'user_id', 'mastered'),
    )


class PracticeExam(Base):
    __tablename__ = 'practice_exams'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id'), nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    lives: Mapped[int] = mapped_column(Integer, nullable=False, server_default='3')
    answered: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    correct: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    points: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    snapshots: Mapped[list['PracticeSnapshot']] = relationship(order_by='PracticeSnapshot.position', cascade='all, delete-orphan')
    __table_args__ = (
        CheckConstraint("mode IN ('package', 'unlimited', 'review')", name='ck_practice_mode'),
        CheckConstraint('lives BETWEEN 0 AND 3', name='ck_practice_lives'),
        Index('ix_practice_exams_user_active', 'user_id', 'finished_at'),
    )


class PracticeSnapshot(Base):
    __tablename__ = 'practice_snapshots'
    id: Mapped[int] = mapped_column(primary_key=True)
    exam_id: Mapped[int] = mapped_column(ForeignKey('practice_exams.id', ondelete='CASCADE'), nullable=False, index=True)
    question_id: Mapped[int] = mapped_column(ForeignKey('questions.id', ondelete='RESTRICT'), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[list['PracticeOption']] = relationship(order_by='PracticeOption.position', cascade='all, delete-orphan')
    __table_args__ = (UniqueConstraint('exam_id', 'position'), CheckConstraint('position > 0', name='ck_practice_position'))


class PracticeOption(Base):
    __tablename__ = 'practice_options'
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey('practice_snapshots.id', ondelete='CASCADE'), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    __table_args__ = (UniqueConstraint('snapshot_id', 'position'), CheckConstraint('position BETWEEN 1 AND 4', name='ck_practice_option_position'))


class PracticeAnswer(Base):
    __tablename__ = 'practice_answers'
    id: Mapped[int] = mapped_column(primary_key=True)
    exam_id: Mapped[int] = mapped_column(ForeignKey('practice_exams.id', ondelete='CASCADE'), nullable=False, index=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey('practice_snapshots.id', ondelete='RESTRICT'), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    selected_position: Mapped[int] = mapped_column(Integer, nullable=False)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (UniqueConstraint('exam_id', 'sequence'), CheckConstraint('selected_position BETWEEN 1 AND 4', name='ck_practice_answer_position'))


class ScoreEvent(Base):
    __tablename__ = 'score_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id'), nullable=False)
    question_id: Mapped[int] = mapped_column(ForeignKey('questions.id', ondelete='RESTRICT'), nullable=False)
    answer_id: Mapped[Optional[int]] = mapped_column(ForeignKey('practice_answers.id', ondelete='RESTRICT'), unique=True)
    exam_item_id: Mapped[Optional[int]] = mapped_column(ForeignKey('exam_items.id', ondelete='CASCADE'), index=True)
    tehran_date: Mapped[date] = mapped_column(Date, nullable=False)
    __table_args__ = (
        UniqueConstraint('user_id', 'question_id', 'tehran_date', name='uq_score_user_question_day'),
        Index('ix_score_events_user_day', 'user_id', 'tehran_date'),
        CheckConstraint('(answer_id IS NOT NULL AND exam_item_id IS NULL) OR (answer_id IS NULL AND exam_item_id IS NOT NULL)', name='ck_score_source'),
    )
