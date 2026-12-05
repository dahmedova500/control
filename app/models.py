from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Statement(Base):
    __tablename__ = "statements"
    __table_args__ = (
        UniqueConstraint(
            "exam_date",
            "direction",
            "subject",
            "course",
            "group_name",
            "kind",
            name="uq_statement_key",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exam_date: Mapped[date] = mapped_column(Date, index=True)
    exam_time: Mapped[str] = mapped_column(String(16), default="")
    direction: Mapped[str] = mapped_column(String(400))
    subject: Mapped[str] = mapped_column(String(400))
    course: Mapped[str] = mapped_column(String(16), default="")
    group_name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(64), default="Экзамен")
    form: Mapped[str] = mapped_column(String(64), default="письменно")
    room: Mapped[str] = mapped_column(String(64), default="")
    teacher: Mapped[str] = mapped_column(String(200), default="")
    planned_print_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(32), default="waiting_print", index=True)
    actual_print_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    sheets_printed: Mapped[bool] = mapped_column(Boolean, default=False)
    sheets_printed_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    closed_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class Holiday(Base):
    __tablename__ = "holidays"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True)
    title: Mapped[str] = mapped_column(String(200), default="Нерабочий день")


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)
    actor: Mapped[str] = mapped_column(String(80), default="сотрудник")
    action: Mapped[str] = mapped_column(String(80))
    statement_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    details: Mapped[str] = mapped_column(Text, default="")


STATUS_LABELS = {
    "waiting_print": "Ждёт печати",
    "printed": "Напечатана",
    "closed": "Закрыта",
    "blocked": "Заблокирована",
    "closed_late": "Закрыта с опозданием",
}

FORM_LABELS = {
    "письменно": "письменно",
    "комп. экз.": "комп. экз.",
    "защита": "защита",
    "устно": "устно",
    "показ": "показ",
}
