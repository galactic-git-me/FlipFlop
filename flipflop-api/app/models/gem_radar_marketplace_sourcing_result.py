"""Durable product-page variant evidence captured by the Gem Radar extension."""
from datetime import datetime

from sqlalchemy import DateTime, Integer, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class GemRadarMarketplaceSourcingResult(Base):
    __tablename__ = "gem_radar_marketplace_sourcing_results"
    __table_args__ = (
        UniqueConstraint(
            "job_id", "marketplace", "marketplace_listing_id",
            name="uq_gem_radar_sourcing_job_market_listing",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    marketplace: Mapped[str] = mapped_column(String(40), nullable=False)
    marketplace_listing_id: Mapped[str] = mapped_column(String(255), nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
