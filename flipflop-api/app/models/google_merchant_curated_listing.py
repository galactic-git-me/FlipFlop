"""Merchant Center state for made-to-order curated Playbook offers."""
from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class GoogleMerchantCuratedListing(Base):
    __tablename__ = "google_merchant_curated_listings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    curated_build_id: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    offer_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="sync_pending")
    listing_url: Mapped[str | None] = mapped_column(String(1000))
    last_payload_hash: Mapped[str | None] = mapped_column(String(64))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

