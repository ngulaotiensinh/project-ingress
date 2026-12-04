"""
Auth Router using Azure Easy Auth
When deployed to Azure App Service/Functions with Easy Auth enabled,
Azure automatically injects authentication headers into requests.
"""
import os
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel
from dotenv import load_dotenv

from database import User
from shared.db_utils import get_db_session
from services.auth_service import validate_user
from services import telegram_service

load_dotenv()

router = APIRouter(prefix="/auth", tags=["auth"])

FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173")

class TelegramCodeRequest(BaseModel):
    code: str

def get_db():
    session = get_db_session()
    try:
        yield session
    finally:
        session.close()

@router.get("/login")
async def login_redirect():
    """Redirects to Azure Easy Auth login."""
    return RedirectResponse(url="/.auth/login/aad?post_login_redirect_uri=" + FRONTEND_URL)

@router.get("/me")
async def get_current_user(request: Request, db: Session = Depends(get_db)):
    """Returns current user info based on Azure Easy Auth headers."""
    user = validate_user(request)
    
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    return {"user": user}

@router.get("/telegram/status")
async def telegram_status(request: Request):
    """Returns Telegram connection status."""
    user = validate_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    status_info = dict(telegram_service.get_telegram_status())
    # Tells the dashboard whether to show the code page to this user (role from the DB).
    status_info["can_submit_code"] = user.get("role") == "ADMIN"
    return status_info

@router.post("/telegram/code")
async def submit_telegram_code(request: Request, body: TelegramCodeRequest):
    """Submits Telegram verification code. ADMIN only (AD-6): it logs the
    ingestion Telegram account in, so it must not be open to every user."""
    user = validate_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if user.get("role") != "ADMIN":
        raise HTTPException(status_code=403, detail="Only an ADMIN can connect Telegram")

    result = await telegram_service.submit_verification_code(body.code)
    return result

@router.get("/logout")
async def logout():
    """Redirects to Azure Easy Auth logout."""
    return RedirectResponse(url="/.auth/logout?post_logout_redirect_uri=" + FRONTEND_URL)
