from fastapi import FastAPI, APIRouter, Depends
from fastapi.middleware.cors import CORSMiddleware
import asyncio
import logging
import os
import sys

# Add current directory to path for imports in Azure Functions context
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

# Now use absolute imports for Azure Functions compatibility
from database import init_db
from routers import tasks, auth
from services.auth_service import require_user, seed_owner
from services.telegram_service import start_telegram_listener, stop_telegram_listener

app = FastAPI(title="Telegram Tasks Ingress")

# Get allowed origins from env or use defaults
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "").split(",") if os.getenv("ALLOWED_ORIGINS") else [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://calm-ocean-026962f00.1.azurestaticapps.net",
]

# CORS for React Frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Create API Router to mount everything under /api
# This aligns local dev with Azure Functions default prefix.
# Every route under it, current and future, passes the Cloudflare Access check
# (AD-6). /api/health is registered on `app` directly and stays open.
api_router = APIRouter(prefix="/api", dependencies=[Depends(require_user)])
api_router.include_router(tasks.router)
api_router.include_router(auth.router)

app.include_router(api_router)

@app.on_event("startup")
async def startup_event():
    # Database Initialisation
    try:
        init_db()
    except Exception as e:
        print(f"DB Init failed: {e}")

    # First start on an empty users table: OWNER_EMAIL becomes ADMIN
    try:
        seed_owner()
    except Exception as e:
        logging.error(f"Owner seeding failed: {e}")

    # Start Telegram Listener in background (only if not in Azure Functions)
    # Azure Functions are stateless, so Telegram listener won't persist
    if not os.getenv("FUNCTIONS_WORKER_RUNTIME"):
        asyncio.create_task(start_telegram_listener())

@app.on_event("shutdown")
async def shutdown_event():
    if not os.getenv("FUNCTIONS_WORKER_RUNTIME"):
        await stop_telegram_listener()

@app.get("/api/health")
def health_check():
    return {"status": "ok"}
