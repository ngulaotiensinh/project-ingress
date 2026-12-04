#!/usr/bin/env python3
"""
Test Script for Backend Authentication and Database Connectivity
Run from project root: python test_scripts/test_backend.py
"""
import os
import sys

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from dotenv import load_dotenv
load_dotenv()

print("=" * 60)
print("BACKEND TEST SCRIPT")
print("=" * 60)

# ============================================================
# TEST 1: Database Connectivity
# ============================================================
print("\n[TEST 1] Database Connectivity")
print("-" * 40)

users = []
try:
    from backend.shared.db_utils import get_db_session, DATABASE_URL
    print(f"  DB URL (masked): {DATABASE_URL[:30]}..." if len(DATABASE_URL) > 30 else f"  DB URL: {DATABASE_URL}")
    
    session = get_db_session()
    from sqlalchemy import text
    result = session.execute(text("SELECT 1")).scalar()
    print(f"  ✅ Connection OK. Query Result: {result}")
    session.close()
except Exception as e:
    print(f"  ❌ Connection FAILED: {e}")

# ============================================================
# TEST 2: Users Table Check
# ============================================================
print("\n[TEST 2] Users Table Check")
print("-" * 40)

try:
    session = get_db_session()
    result = session.execute(text("SELECT email, role, full_name FROM users LIMIT 5"))
    users = result.fetchall()
    
    if users:
        print(f"  ✅ Found {len(users)} user(s) in the 'users' table:")
        for u in users:
            print(f"     - {u[0]} | Role: {u[1]} | Name: {u[2]}")
    else:
        print("  ⚠️  No users found in 'users' table. Auth will fail for everyone.")
    session.close()
except Exception as e:
    print(f"  ❌ Users table check FAILED: {e}")

# ============================================================
# TEST 3: Auth Service (Simulated)
# ============================================================
print("\n[TEST 3] Auth Service (Simulated Request)")
print("-" * 40)

try:
    from backend.services.auth_service import validate_user
    
    # Create a mock request object
    class MockRequest:
        def __init__(self, headers):
            self._headers = headers
        @property
        def headers(self):
            return self._headers
    
    # Test with no header
    req_no_auth = MockRequest({})
    user = validate_user(req_no_auth)
    if user is None:
        print("  ✅ No header -> Correctly returned None (Unauthorized)")
    else:
        print(f"  ⚠️  No header -> Unexpectedly returned: {user}")
    
    # X-Dev-User must be ignored unless ENV=local
    saved_env = os.environ.get("ENV")
    os.environ["ENV"] = "production"
    if users and validate_user(MockRequest({"X-Dev-User": users[0][0]})) is None:
        print("  ✅ X-Dev-User ignored when ENV != local")
    elif users:
        print("  ❌ X-Dev-User accepted outside ENV=local (auth bypass)")
    os.environ["ENV"] = "local"

    # Test with X-Dev-User (pick first user from DB if available)
    if users:
        test_email = users[0][0]
        req_dev = MockRequest({"X-Dev-User": test_email})
        user = validate_user(req_dev)
        if user:
            print(f"  ✅ X-Dev-User: {test_email} -> Found: {user}")
        else:
            print(f"  ❌ X-Dev-User: {test_email} -> Not found in DB (unexpected)")
    else:
        print("  ⏭️  Skipping X-Dev-User test (no users in DB)")
        
    # Test with non-existent user
    req_fake = MockRequest({"X-Dev-User": "fake_user_not_in_db@example.com"})
    user = validate_user(req_fake)
    if user is None:
        print("  ✅ Fake user -> Correctly returned None")
    else:
        print(f"  ⚠️  Fake user -> Unexpectedly returned: {user}")

    if saved_env is None:
        os.environ.pop("ENV", None)
    else:
        os.environ["ENV"] = saved_env

except Exception as e:
    print(f"  ❌ Auth service test FAILED: {e}")
    import traceback
    traceback.print_exc()

# ============================================================
# TEST 4: API Endpoint Check (Requires Running Server)
# ============================================================
print("\n[TEST 4] API Endpoint (Health Check)")
print("-" * 40)

try:
    import httpx
    
    # Try health endpoint
    try:
        response = httpx.get("http://127.0.0.1:8000/api/health", timeout=3)
        print(f"  ✅ /api/health -> {response.status_code}: {response.text}")
    except httpx.ConnectError:
        print("  ⏭️  Server not running (localhost:8000). Skipping HTTP tests.")
        print("     Start with: cd backend && uvicorn main:app --reload")
except ImportError:
    print("  ⏭️  httpx not available for HTTP tests")

# ============================================================
# SUMMARY
# ============================================================
print("\n" + "=" * 60)
print("TEST COMPLETE")
print("=" * 60)
print("""
Next Steps:
1. If DB connection failed, check your .env file has:
   DB_URL=postgresql://...

2. If no users found, add a user to the 'users' table:
   INSERT INTO users (email, role, full_name) VALUES ('your@email.com', 'ADMIN', 'Your Name');

3. To test API endpoints with auth, set ENV=local in .env, run the server and use:
   curl -H "X-Dev-User: your@email.com" http://localhost:8000/api/tasks
""")
