from fastapi import FastAPI, APIRouter, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import asyncio
import logging
import os
import sys

current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)

from database import init_db, run_migrations, seed_owner_user
from routers import tasks, auth
from services.auth_service import is_local_env
from services.telegram_service import start_telegram_listener, stop_telegram_listener

app = FastAPI(title="Telegram Tasks Ingress")

# CORS stays off outside ENV=local (AD-13, E04-REQ-13)
if is_local_env():
    raw_origins = os.getenv("ALLOWED_ORIGINS", "").strip()
    allowed_origins = [o.strip() for o in raw_origins.split(",") if o.strip()] if raw_origins else [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# Mount all API endpoints under /api with token check enforced at router level (AD-6, AD-8)
api_router = APIRouter(prefix="/api", dependencies=[Depends(auth.require_user)])
api_router.include_router(tasks.router)
api_router.include_router(auth.router)
app.include_router(api_router)


@app.on_event("startup")
async def startup_event():
    if is_local_env():
        init_db()
    else:
        run_migrations()
        seed_owner_user()

    if os.getenv("DISABLE_TELEGRAM_LISTENER", "").strip().lower() != "true":
        asyncio.create_task(start_telegram_listener())


@app.on_event("shutdown")
async def shutdown_event():
    if os.getenv("DISABLE_TELEGRAM_LISTENER", "").strip().lower() != "true":
        await stop_telegram_listener()


@app.get("/api/health")
def health_check():
    return {"status": "ok"}


def mount_dashboard(target_app: FastAPI, static_dir: str) -> None:
    """Serve the built React SPA from the same origin (AD-13, E04-REQ-12).

    Register after the API routes: the catch-all must not shadow them.
    """
    if not os.path.isdir(static_dir):
        return

    assets_dir = os.path.join(static_dir, "assets")
    if os.path.isdir(assets_dir):
        target_app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    index_html = os.path.join(static_dir, "index.html")
    static_root = os.path.realpath(static_dir)

    # no-store keeps a cached dashboard from showing while the PC is off (E04-REQ-21).
    @target_app.get("/", include_in_schema=False)
    def serve_spa_root():
        if os.path.isfile(index_html):
            return FileResponse(index_html, headers={"Cache-Control": "no-store"})
        raise HTTPException(status_code=404, detail="Dashboard not built")

    @target_app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa_fallback(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")

        candidate = os.path.realpath(os.path.join(static_root, full_path))
        if candidate.startswith(static_root + os.sep) and os.path.isfile(candidate):
            return FileResponse(candidate)

        if os.path.isfile(index_html):
            return FileResponse(index_html, headers={"Cache-Control": "no-store"})
        raise HTTPException(status_code=404, detail="Not Found")


mount_dashboard(app, os.path.join(current_dir, "static"))
