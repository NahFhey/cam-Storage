"""
CAM Tracking Kiosk server.

Run with ``python3 main.py`` (or ``uvicorn main:app``). Endpoints live in
``app/routers``; domain logic in ``business_logic.py`` and ``entry_parser.py``.
"""
import logging
import os
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

import config
from app.body_limit import UploadBodyLimitMiddleware
from app.limiter import limiter
from app.routers import analytics, auth, cam_items, jobs, moves, priority, system, drawings
from database import init_database, migrate_database, reset_pool

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(os.getenv('CAM_LOG_PATH', 'cam_tracking.log')),
        logging.StreamHandler(sys.stdout)
    ]
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize and migrate the database on startup."""
    migrate_database()
    init_database()
    if config.DEMO_MODE:
        from seed_demo import seed_if_empty
        seed_if_empty(config.DATABASE_PATH)
    yield
    await reset_pool()


app = FastAPI(title="CAM Tracking Kiosk API", version=system.APP_VERSION, lifespan=lifespan)
app.add_middleware(UploadBodyLimitMiddleware)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

for module in (auth, jobs, cam_items, moves, priority, analytics, system, drawings):
    app.include_router(module.router)

class RevalidatingStaticFiles(StaticFiles):
    """Revalidate kiosk assets after in-place updates, retaining conditional GETs."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/static", RevalidatingStaticFiles(directory="static"), name="static")


@app.get("/", include_in_schema=False)
async def root():
    if config.DEMO_MODE:
        return FileResponse("static/demo.html")
    return RedirectResponse("/static/index.html")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host=config.HOST, port=config.PORT, reload=False)
