"""ORM models for 3MF daily quota tracking and authorization pacing."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Integer, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from makerhub.core.db import Base


class ThreeMfQuotaUsage(Base):
    """Per-site, per-Shanghai-day 3MF authorization quota usage counter."""

    __tablename__ = "three_mf_quota_usage"

    site: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    used: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
        default=0,
    )


class ThreeMfPacing(Base):
    """Per-site next allowed timestamp for serializing 3MF authorization requests."""

    __tablename__ = "three_mf_pacing"

    site: Mapped[str] = mapped_column(Text, primary_key=True)
    next_allowed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
