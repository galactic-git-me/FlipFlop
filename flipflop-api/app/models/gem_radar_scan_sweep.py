"""Durable plan and per-task outcomes for a browser-extension scan sweep."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class GemRadarScanSweep(Base):
    __tablename__ = "gem_radar_scan_sweeps"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    run_by: Mapped[str] = mapped_column(String(20), nullable=False)
    extension_version: Mapped[str | None] = mapped_column(String(80))
    planned_pairs: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class GemRadarScanPairOutcome(Base):
    __tablename__ = "gem_radar_scan_pair_outcomes"
    __table_args__ = (
        UniqueConstraint(
            "sweep_id", "search_id", "marketplace", "condition",
            name="uq_gem_radar_scan_pair_outcome",
        ),
        Index("ix_gem_radar_scan_pair_outcomes_sweep_id", "sweep_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sweep_id: Mapped[str] = mapped_column(
        String(120), ForeignKey("gem_radar_scan_sweeps.id", ondelete="CASCADE"), nullable=False
    )
    search_id: Mapped[str] = mapped_column(String(255), nullable=False)
    search_run_id: Mapped[str | None] = mapped_column(String(255))
    marketplace: Mapped[str] = mapped_column(String(40), nullable=False)
    condition: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    listing_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    api_accepted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    api_rejected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dropped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    api_submission_status: Mapped[str] = mapped_column(String(20), nullable=False)
    error_message: Mapped[str | None] = mapped_column(String(2000))
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
