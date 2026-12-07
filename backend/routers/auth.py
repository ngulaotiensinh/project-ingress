"""
Auth Router (Cloudflare Access + local dev mode)
Cloudflare Access injects Cf-Access-Jwt-Assertion / CF_Authorization cookie.
"""
from fastapi import APIRouter, Request, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel

from shared.db_utils import get_db_session
from services.auth_service import validate_user, is_local_env
from services import telegram_service

router = APIRouter(prefix="/auth", tags=["auth"])


class TelegramCodeRequest(BaseModel):
    code: str


def get_db():
    session = get_db_session()
    try:
        yield session
    finally:
        session.close()


def require_user(request: Request):
    """Auth dependency used by API router and endpoints."""
    user = validate_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def require_admin(user: dict = Depends(require_user)):
    """Admin-only dependency for Telegram login endpoints (AD-6)."""
    if user.get("role") != "ADMIN":
        raise HTTPException(status_code=403, detail="Only an ADMIN can connect Telegram")
    return user


@router.get("/me")
async def get_current_user(user: dict = Depends(require_user)):
    """Returns current user info based on Cloudflare Access token or local dev header."""
    return {"user": user, "auth_mode": "local" if is_local_env() else "cloudflare"}


@router.get("/telegram/status")
async def telegram_status(user: dict = Depends(require_user)):
    """Returns Telegram connection status."""
    status_info = dict(telegram_service.get_telegram_status())
    # Tells the dashboard whether to show the code page to this user (role from the DB).
    status_info["can_submit_code"] = user.get("role") == "ADMIN"
    return status_info


@router.post("/telegram/request-code")
async def request_telegram_code(user: dict = Depends(require_admin)):
    """Requests a fresh Telegram login code. ADMIN only (AD-6 / E01-REQ-15)."""
    return await telegram_service.request_login_code()


@router.post("/telegram/code")
async def submit_telegram_code(body: TelegramCodeRequest, user: dict = Depends(require_admin)):
    """Submits Telegram verification code. ADMIN only (AD-6): it logs the
    ingestion Telegram account in, so it must not be open to every user."""
    result = await telegram_service.submit_verification_code(body.code)
    return result
