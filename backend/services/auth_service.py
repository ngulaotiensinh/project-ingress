import base64
import json
import logging
import os
from fastapi import Request, HTTPException
from sqlalchemy import text

from shared.db_utils import get_db_session


def is_local_env() -> bool:
    """True only when ENV is explicitly set to 'local'. Unset means not local."""
    return os.getenv("ENV", "").strip().lower() == "local"

def validate_user(req: Request):
    """
    Validates user from Azure Easy Auth Headers.
    Returns user dict {email, role, full_name} or None if unauthorized.
    """
    email = req.headers.get("X-MS-CLIENT-PRINCIPAL-NAME")
    
    # Fallback: Decode SWA Blob if name header is missing
    if not email:
        header_blob = req.headers.get("x-ms-client-principal")
        if header_blob:
            try:
                decoded = base64.b64decode(header_blob).decode('utf-8')
                principal = json.loads(decoded)
                email = principal.get("userDetails")
                logging.info(f"Decoded email from SWA blob: {email}")
            except Exception as e:
                logging.error(f"Failed to decode x-ms-client-principal: {e}")
    
    # LOCAL DEV ONLY: impersonation header, honored only when ENV=local (AD-6).
    # Anywhere else it would let any caller pose as any whitelisted user.
    dev_user = req.headers.get("X-Dev-User")
    if not email and dev_user:
        if is_local_env():
            email = dev_user
        else:
            logging.warning("Ignored X-Dev-User header: ENV is not 'local'.")

    if not email:
        logging.warning("No auth header found.")
        return None
        
    session = get_db_session()
    try:
        result = session.execute(text("SELECT email, role, full_name FROM users WHERE email = :email"), {"email": email})
        user = result.fetchone()
        
        if user:
            return {
                "email": user[0],
                "role": user[1],
                "full_name": user[2]
            }
        else:
            logging.warning(f"User {email} not found in whitelist.")
            return None
    except Exception as e:
        logging.error(f"Auth DB check failed: {e}")
        return None
    finally:
        session.close()

def require_role(req: Request, role: str):
    """Dependency helper to enforce role."""
    user = validate_user(req)
    if not user:
        return False, "Unauthorized", None
        
    if user['role'] != role and user['role'] != 'ADMIN':
        return False, "Forbidden", user
        
    return True, None, user
