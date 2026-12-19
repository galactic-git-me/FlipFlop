import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.app_settings import AppSettings
from app.services.storefront_delivery import load_delivery_settings


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("saved_days", "expected_days"),
    [(None, (8, 4, 17)), ((5, 3, 10), (5, 3, 10)), ((12, 6, 21), (12, 6, 21))],
)
async def test_delivery_defaults_preserve_saved_settings(saved_days, expected_days):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(AppSettings.__table__.create)
        sessions = async_sessionmaker(engine)
        fields = (
            "standard_curated_custom_days",
            "speedy_curated_custom_days",
            "flexible_curated_custom_days",
        )
        if saved_days is not None:
            async with sessions.begin() as session:
                session.add(AppSettings(name="default", **dict(zip(fields, saved_days))))

        async with sessions.begin() as session:
            settings = await load_delivery_settings(session)
            assert tuple(getattr(settings, field) for field in fields) == expected_days

        async with sessions.begin() as session:
            settings = await load_delivery_settings(session)
            assert tuple(getattr(settings, field) for field in fields) == expected_days
    finally:
        await engine.dispose()
