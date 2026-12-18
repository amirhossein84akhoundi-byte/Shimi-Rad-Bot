from __future__ import annotations


from datetime import date, datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)  # Telegram user ID
    name: Mapped[Optional[str]] = mapped_column(String(100))
    grade: Mapped[Optional[int]] = mapped_column(Integer)
    avatar: Mapped[Optional[str]] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (CheckConstraint('grade IN (10, 11, 12)', name='ck_user_grade'),)


class UserContact(Base):
    __tablename__ = 'user_contacts'
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    phone_number: Mapped[str] = mapped_column(String(32), nullable=False)
    shared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (CheckConstraint("length(trim(phone_number)) > 0", name='ck_contact_phone_not_empty'),)


class Question(Base):
    __tablename__ = "questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    grade: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    chapter_id: Mapped[Optional[int]] = mapped_column(ForeignKey('chapters.id', ondelete='SET NULL'), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[list['QuestionOption']] = relationship(back_populates='question', cascade='all, delete-orphan', order_by='QuestionOption.position')
    __table_args__ = (CheckConstraint('grade IN (10, 11, 12)', name='ck_question_grade'),)


class QuestionOption(Base):
    __tablename__ = 'question_options'
    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(ForeignKey('questions.id', ondelete='CASCADE'), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    question: Mapped[Question] = relationship(back_populates='options')
    __table_args__ = (UniqueConstraint('question_id', 'position'), CheckConstraint('position BETWEEN 1 AND 4', name='ck_option_position'))


class Exam(Base):
    __tablename__ = 'exams'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False, unique=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    items: Mapped[list['ExamItem']] = relationship(back_populates='exam', order_by='ExamItem.position')


class ExamItem(Base):
    __tablename__ = 'exam_items'
    id: Mapped[int] = mapped_column(primary_key=True)
    exam_id: Mapped[int] = mapped_column(ForeignKey('exams.id', ondelete='CASCADE'), nullable=False, index=True)
    question_id: Mapped[Optional[int]] = mapped_column(ForeignKey('questions.id', ondelete='SET NULL'), index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    selected_position: Mapped[Optional[int]] = mapped_column(Integer)
    exam: Mapped[Exam] = relationship(back_populates='items')
    options: Mapped[list['ExamItemOption']] = relationship(back_populates='item', order_by='ExamItemOption.position', cascade='all, delete-orphan')
    __table_args__ = (UniqueConstraint('exam_id', 'position'), CheckConstraint('position BETWEEN 1 AND 10', name='ck_item_position'), CheckConstraint('selected_position BETWEEN 1 AND 4', name='ck_selected_position'))


class ExamItemOption(Base):
    __tablename__ = 'exam_item_options'
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey('exam_items.id', ondelete='CASCADE'), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    item: Mapped[ExamItem] = relationship(back_populates='options')
    __table_args__ = (UniqueConstraint('item_id', 'position'), CheckConstraint('position BETWEEN 1 AND 4', name='ck_item_option_position'))



class Referral(Base):
    __tablename__ = 'referrals'
    id: Mapped[int] = mapped_column(primary_key=True)
    referrer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id'), nullable=False, index=True)
    referred_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id'), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (CheckConstraint('referrer_id <> referred_id', name='ck_referral_not_self'),)



class Plan(Base):
    __tablename__ = 'plans'
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    duration_days: Mapped[int] = mapped_column(Integer, nullable=False)
    price_toman: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default='true')
    __table_args__ = (CheckConstraint('duration_days > 0', name='ck_plan_duration'), CheckConstraint('price_toman >= 0', name='ck_plan_price'))


class Subscription(Base):
    __tablename__ = 'subscriptions'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id'), nullable=False, index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey('plans.id', ondelete='RESTRICT'), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    __table_args__ = (CheckConstraint('ends_at > starts_at', name='ck_subscription_period'),)


class Payment(Base):
    __tablename__ = 'payments'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id'), nullable=False, index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey('plans.id', ondelete='RESTRICT'), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="'pending'")
    receipt_text: Mapped[str] = mapped_column(Text, nullable=False)
    decided_by: Mapped[Optional[int]] = mapped_column(BigInteger)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (CheckConstraint("status IN ('pending', 'approved', 'rejected')", name='ck_payment_status'), CheckConstraint('length(trim(receipt_text)) > 0', name='ck_payment_receipt'),)



class AdminRole(Base):
    __tablename__ = 'admin_roles'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, server_default="'admin'")
    granted_by: Mapped[Optional[int]] = mapped_column(BigInteger)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (CheckConstraint("role IN ('owner', 'admin')", name='ck_admin_role'),)


class Setting(Base):
    __tablename__ = 'settings'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_by: Mapped[Optional[int]] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SettingAudit(Base):
    __tablename__ = 'settings_audit'
    id: Mapped[int] = mapped_column(primary_key=True)
    setting_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    old_value: Mapped[Optional[str]] = mapped_column(Text)
    new_value: Mapped[str] = mapped_column(Text, nullable=False)
    changed_by: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())



class Chapter(Base):
    __tablename__ = 'chapters'
    id: Mapped[int] = mapped_column(primary_key=True)
    grade: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default='1')
    __table_args__ = (UniqueConstraint('grade', 'title'), UniqueConstraint('grade', 'position'), CheckConstraint('grade IN (10, 11, 12)', name='ck_chapter_grade'), CheckConstraint('position > 0', name='ck_chapter_position'))


class Package(Base):
    __tablename__ = 'packages'
    id: Mapped[int] = mapped_column(primary_key=True)
    grade: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default='1')
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default='true')
    __table_args__ = (UniqueConstraint('grade', 'name'), UniqueConstraint('grade', 'position'), CheckConstraint('grade IN (10, 11, 12)', name='ck_package_grade'), CheckConstraint('position > 0', name='ck_package_position'))


class PackageQuestion(Base):
    __tablename__ = 'package_questions'
    id: Mapped[int] = mapped_column(primary_key=True)
    package_id: Mapped[int] = mapped_column(ForeignKey('packages.id', ondelete='CASCADE'), nullable=False, index=True)
    question_id: Mapped[int] = mapped_column(ForeignKey('questions.id', ondelete='CASCADE'), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (UniqueConstraint('package_id', 'position'), UniqueConstraint('package_id', 'question_id'), CheckConstraint('position > 0', name='ck_package_question_position'))



class Broadcast(Base):
    __tablename__ = 'broadcasts'
    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id'), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default='queued')
    total: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    sent: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    failed: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    __table_args__ = (CheckConstraint("status IN ('queued', 'sending', 'done', 'cancelled')", name='ck_broadcast_status'), CheckConstraint('length(trim(text)) BETWEEN 1 AND 4096', name='ck_broadcast_text'), CheckConstraint('total >= 0 AND sent >= 0 AND failed >= 0', name='ck_broadcast_counts'), Index('ix_broadcasts_status_id', 'status', 'id'))


class BroadcastDelivery(Base):
    __tablename__ = 'broadcast_deliveries'
    id: Mapped[int] = mapped_column(primary_key=True)
    broadcast_id: Mapped[int] = mapped_column(ForeignKey('broadcasts.id', ondelete='CASCADE'), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default='pending')
    error: Mapped[Optional[str]] = mapped_column(Text)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint('broadcast_id', 'user_id'), CheckConstraint("status IN ('pending', 'sent', 'failed')", name='ck_delivery_status'), Index('ix_broadcast_deliveries_broadcast_status', 'broadcast_id', 'status'))



class ReminderConfig(Base):
    __tablename__ = 'reminder_configs'
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default='false')
    hour: Mapped[int] = mapped_column(Integer, nullable=False, server_default='20')
    minute: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (CheckConstraint('hour BETWEEN 0 AND 23', name='ck_reminder_hour'), CheckConstraint('minute BETWEEN 0 AND 59', name='ck_reminder_minute'))


class ReminderJob(Base):
    __tablename__ = 'reminder_jobs'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    tehran_date: Mapped[date] = mapped_column(Date, nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default='pending')
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint('user_id', 'tehran_date', name='uq_reminder_user_day'), CheckConstraint("status IN ('pending', 'sending', 'sent', 'failed')", name='ck_reminder_job_status'), Index('ix_reminder_jobs_status_id', 'status', 'id'))



class Avatar(Base):
    __tablename__ = 'avatars'
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(60), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default='1')
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default='true')
    __table_args__ = (CheckConstraint('length(trim(code)) > 0', name='ck_avatar_code'), CheckConstraint('position > 0', name='ck_avatar_position'))


class UserSession(Base):
    """One pending prompt per user, so a restart does not swallow the answer."""
    __tablename__ = 'user_sessions'
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    data: Mapped[Optional[str]] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (CheckConstraint('length(trim(kind)) > 0', name='ck_session_kind'),)


class Job(Base):
    """Durable worker queue with attempts and a lease, so a killed run is retried."""
    __tablename__ = 'jobs'
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    ref_id: Mapped[Optional[int]] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default='queued')
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    error: Mapped[Optional[str]] = mapped_column(Text)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    __table_args__ = (CheckConstraint("kind IN ('broadcast', 'reminder')", name='ck_job_kind'), CheckConstraint("status IN ('queued', 'running', 'done', 'failed', 'cancelled')", name='ck_job_status'), CheckConstraint('attempts >= 0', name='ck_job_attempts'), Index('ix_jobs_status_run_after', 'status', 'run_after'), Index('ix_jobs_kind_ref', 'kind', 'ref_id'))
