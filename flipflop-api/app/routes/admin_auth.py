import os
import re
from hmac import compare_digest

import structlog
from fastapi import APIRouter, HTTPException, Depends, Header, Request
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.admin_auth import AdminLoginRequest, AdminTokenResponse, AdminUserResponse
from app.services.admin_auth_service import admin_login, create_admin_access_token, get_admin_by_token
from app.models.admin_user import AdminUser
from app.config import get_settings

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/auth", tags=["admin-auth"])


# The only GET paths ADMIN_READ_TOKEN opens. Keep this list explicit: other
# admin reads return settings, logs or buyer data.
READ_TOKEN_PATHS = re.compile(
    r"/api/(?:"
    r"manual-builds/(?:\d+)?"
    r"|curated-builds"
    r"|commerce-intelligence/playbook-service/"
    r"(?:proposals(?:/\d+)?|automation|book|refresh/jobs/active|refresh/[0-9A-Za-z-]+)"
    r")"
)
READ_TOKEN_MIN_LENGTH = 32
READ_TOKEN_ROLE = "reader"


def _is_read_token(supplied: str) -> bool:
    """Match the opt-in DEV read credential; unset, short or non-DEV never matches."""
    settings = get_settings()
    if str(settings.app_env or "").strip().casefold() not in {"dev", "development", "test", "testing"}:
        return False
    expected = settings.admin_read_token.strip()
    return len(expected) >= READ_TOKEN_MIN_LENGTH and compare_digest(supplied.encode(), expected.encode())


async def get_current_admin(
    request: Request,
    authorization: str = Header(None),
    db: AsyncSession = Depends(get_db),
) -> AdminUser:
    """Resolve the admin identity.

    Loopback impersonation is an explicit local-only opt-in. In production,
    reverse proxies commonly connect over loopback, so socket trust is unsafe.
    """
    client_host = request.client.host if request.client else None
    app_env = str(get_settings().app_env or "").strip().casefold()
    if (
        client_host in {"127.0.0.1", "::1", "localhost"}
        and app_env in {"dev", "test", "testing"}
        and get_settings().dev_loopback_admin_auth
    ):
        result = await db.execute(
            select(AdminUser).where(AdminUser.is_active.is_(True)).order_by(AdminUser.id)
        )
        admin = result.scalars().first()
        if not admin:
            raise HTTPException(status_code=503, detail="No active admin account is configured")
        return admin

    if not authorization:
        raise HTTPException(status_code=401, detail="Missing authorization header")

    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=401, detail="Invalid authorization header format")

    if _is_read_token(parts[1]):
        if request.method != "GET" or not READ_TOKEN_PATHS.fullmatch(request.scope["path"]):
            raise HTTPException(status_code=403, detail="The read token cannot use this route")
        # A transient identity, never stored: these routes do not record an actor.
        return AdminUser(id=0, email="read-token@localhost", name="DEV read token", role=READ_TOKEN_ROLE, is_active=True)

    admin = await get_admin_by_token(db, parts[1])
    if not admin:
        raise HTTPException(status_code=401, detail="Invalid or expired admin token")

    return admin


@router.post("/login", response_model=AdminTokenResponse)
async def admin_login_endpoint(
    request: AdminLoginRequest,
    db: AsyncSession = Depends(get_db),
) -> AdminTokenResponse:
    admin, access_token = await admin_login(db=db, email=request.email, password=request.password)

    if not admin:
        raise HTTPException(status_code=401, detail="Invalid email or password")

    return AdminTokenResponse(access_token=access_token)


DEV_APP_ENVS = {"dev", "development"}


class AdminDevLoginRequest(BaseModel):
    email: EmailStr


@router.post("/dev-login", response_model=AdminTokenResponse)
async def admin_dev_login_endpoint(
    body: AdminDevLoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AdminTokenResponse:
    """Issue a session from the loopback-only DEV launcher."""
    settings = get_settings()
    client_host = request.client.host if request.client else None
    listener = request.scope.get("server")
    expected_key = os.environ.get("FLIPFLOP_LOCAL_ADMIN_KEY", "")
    supplied_key = request.headers.get("x-flipflop-local-admin", "")
    app_env = str(settings.app_env or "").strip().casefold()
    if not (
        client_host == "127.0.0.1"
        and listener == ("127.0.0.1", 4311)
        and app_env in DEV_APP_ENVS
        and expected_key
        and supplied_key.isascii()
        and compare_digest(supplied_key, expected_key)
    ):
        raise HTTPException(status_code=404, detail="Not Found")

    result = await db.execute(
        select(AdminUser).where(AdminUser.email == body.email.lower(), AdminUser.is_active.is_(True))
    )
    admin = result.scalar_one_or_none()
    if not admin:
        raise HTTPException(status_code=401, detail="No active admin for that email")

    log.info("admin_auth.dev_login_success", admin_id=admin.id)
    return AdminTokenResponse(access_token=create_admin_access_token(admin.id))


@router.get("/me", response_model=AdminUserResponse)
async def get_current_admin_endpoint(
    admin: AdminUser = Depends(get_current_admin),
) -> AdminUserResponse:
    return AdminUserResponse.model_validate(admin)
