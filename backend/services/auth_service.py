import base64
import json
import logging
from fastapi import Request, HTTPException
from sqlalchemy import text

from shared.db_utils import get_db_session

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
    
    # FOR LOCAL DEV ONLY: Allow impersonation header
    if not email and req.headers.get("X-Dev-User"):
        email = req.headers.get("X-Dev-User")
        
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
