from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow():
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("sex IN ('male', 'female')"),
        CheckConstraint("bodyweight > 0"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    scoring: Mapped[str] = mapped_column(String(8), server_default="wilks")
    nickname: Mapped[str] = mapped_column(String(64))
    sex: Mapped[str] = mapped_column(String(10))
    bodyweight: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    timezone: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LiftResult(Base):
    __tablename__ = "lift_results"
    __table_args__ = (
        UniqueConstraint("user_id", "submission_key"),
        UniqueConstraint("total_result_id", "movement", name="uq_lift_total_movement"),
        CheckConstraint("movement IN ('bench', 'squat', 'deadlift')"),
        CheckConstraint("lifted > 0 AND bodyweight > 0"),
        CheckConstraint("sex IN ('male', 'female')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    total_result_id: Mapped[int | None] = mapped_column(
        ForeignKey("total_results.id", ondelete="CASCADE", name="fk_lift_total_result"),
        nullable=True,
    )
    movement: Mapped[str] = mapped_column(String(16))
    reps: Mapped[int] = mapped_column(server_default="1")
    lifted: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    bodyweight: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    sex: Mapped[str] = mapped_column(String(10))
    formula_version: Mapped[str] = mapped_column(String(32))
    performed_on: Mapped[date] = mapped_column(Date)
    submission_key: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class TotalResult(Base):
    """A complete three-lift performance on one date, with one weigh-in."""

    __tablename__ = "total_results"
    __table_args__ = (
        UniqueConstraint("user_id", "submission_key"),
        CheckConstraint("squat > 0 AND bench > 0 AND deadlift > 0 AND bodyweight > 0"),
        CheckConstraint("sex IN ('male', 'female')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    squat: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    bench: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    deadlift: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    bodyweight: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    sex: Mapped[str] = mapped_column(String(10))
    formula_version: Mapped[str] = mapped_column(String(32))
    performed_on: Mapped[date] = mapped_column(Date)
    submission_key: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    @property
    def lifted(self):
        return self.squat + self.bench + self.deadlift

    @property
    def movement(self):
        return "total"


class Competition(Base):
    __tablename__ = "competitions"

    id: Mapped[int] = mapped_column(primary_key=True)
    movement: Mapped[str] = mapped_column(String(8), server_default="total")
    scoring: Mapped[str] = mapped_column(String(8), server_default="wilks")
    organizer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(80))
    performed_on: Mapped[date] = mapped_column(Date)
    invite: Mapped[str] = mapped_column(String(40), unique=True)


class CompetitionEntry(Base):
    __tablename__ = "competition_entries"
    __table_args__ = (
        UniqueConstraint("competition_id", "user_id"),
        CheckConstraint(
            "status IN ('joined_pending','admitted','submitted','returned','approved')"
        ),
        CheckConstraint(
            "status IN ('joined_pending','admitted') OR "
            "(bodyweight IS NOT NULL AND squat IS NOT NULL AND bench IS NOT NULL "
            "AND deadlift IS NOT NULL AND sex IS NOT NULL AND formula_version IS NOT NULL)"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    competition_id: Mapped[int] = mapped_column(ForeignKey("competitions.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    bodyweight: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    squat: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    bench: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    deadlift: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    sex: Mapped[str | None] = mapped_column(String(10))
    formula_version: Mapped[str | None] = mapped_column(String(32))
    comment: Mapped[str | None] = mapped_column(String(300))
    revision: Mapped[int] = mapped_column(default=0)
    previous_result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))

    @property
    def total(self):
        return self.squat + self.bench + self.deadlift
