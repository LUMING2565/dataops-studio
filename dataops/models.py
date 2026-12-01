"""Persistent entities for DataOps Studio."""
from datetime import datetime
from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now():
    return datetime.now()


class Base(DeclarativeBase):
    pass


class Dataset(Base):
    __tablename__ = 'datasets'
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    filename: Mapped[str] = mapped_column(String(255), default='')
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Annotator(Base):
    __tablename__ = 'annotators'
    id: Mapped[int] = mapped_column(primary_key=True)
    annotator_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    cost_per_hour: Mapped[float] = mapped_column(Float, default=0.0)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Task(Base):
    __tablename__ = 'tasks'
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    target: Mapped[int] = mapped_column(Integer)
    annotator_id: Mapped[str] = mapped_column(String(80), default='')
    due_date: Mapped[Date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default='待开始')
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Sample(Base):
    __tablename__ = 'samples'
    __table_args__ = (UniqueConstraint('dataset_id', 'sample_id', name='uq_dataset_sample'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(80), index=True)
    sample_id: Mapped[str] = mapped_column(String(120), index=True)
    data_type: Mapped[str] = mapped_column(String(80))
    category: Mapped[str] = mapped_column(String(120), default='未分类')
    source: Mapped[str] = mapped_column(String(200), default='未知')
    batch: Mapped[str] = mapped_column(String(120), index=True)
    status: Mapped[str] = mapped_column(String(30), default='待标注')
    quality_status: Mapped[str] = mapped_column(String(30), default='待质检')
    annotator_id: Mapped[str] = mapped_column(String(80), default='', index=True)
    task_id: Mapped[str] = mapped_column(String(80), default='', index=True)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    content: Mapped[str] = mapped_column(Text, default='')
    extra_json: Mapped[str] = mapped_column(Text, default='{}')
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ErrorType(Base):
    __tablename__ = 'error_types'
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Inspection(Base):
    __tablename__ = 'inspections'
    id: Mapped[int] = mapped_column(primary_key=True)
    sample_pk: Mapped[int] = mapped_column(ForeignKey('samples.id'), index=True)
    result: Mapped[str] = mapped_column(String(20))
    error_type: Mapped[str] = mapped_column(String(120), default='')
    note: Mapped[str] = mapped_column(Text, default='')
    reviewer: Mapped[str] = mapped_column(String(120), default='')
    stage: Mapped[str] = mapped_column(String(30), default='初检')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Rework(Base):
    __tablename__ = 'reworks'
    id: Mapped[int] = mapped_column(primary_key=True)
    sample_pk: Mapped[int] = mapped_column(ForeignKey('samples.id'), index=True)
    inspection_id: Mapped[int] = mapped_column(ForeignKey('inspections.id'))
    error_type: Mapped[str] = mapped_column(String(120))
    assignee: Mapped[str] = mapped_column(String(120), default='')
    status: Mapped[str] = mapped_column(String(30), default='待归因')
    reason: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ReworkEvent(Base):
    __tablename__ = 'rework_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    rework_id: Mapped[int] = mapped_column(ForeignKey('reworks.id'), index=True)
    from_status: Mapped[str] = mapped_column(String(30), default='')
    to_status: Mapped[str] = mapped_column(String(30))
    operator: Mapped[str] = mapped_column(String(120), default='')
    note: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Delivery(Base):
    __tablename__ = 'deliveries'
    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_id: Mapped[str] = mapped_column(String(80), unique=True)
    batch: Mapped[str] = mapped_column(String(120), index=True)
    criteria: Mapped[str] = mapped_column(Text, default='质检合格')
    count: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default='')
    due_date: Mapped[Date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class DeliveryItem(Base):
    __tablename__ = 'delivery_items'
    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_id: Mapped[int] = mapped_column(ForeignKey('deliveries.id'), index=True)
    sample_pk: Mapped[int] = mapped_column(ForeignKey('samples.id'))

