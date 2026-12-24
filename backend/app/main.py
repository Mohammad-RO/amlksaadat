import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.bot.runner import configure_telegram_logging, run_bot
from app.config import settings
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db, init_db
from app.errors import AppError
from app.models import OfficeTelegramBot
from app.routers import admin, auth, kashano, listings, telegram_audience
from app.schemas import HealthOut
from app.services.telegram_broadcasts import run_broadcasts
from app.services.kashano_sync import stop_sync_tasks
from fastapi.responses import JSONResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
configure_telegram_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    stop_event = asyncio.Event()
    bot_task = asyncio.create_task(run_bot(stop_event))
    broadcast_task = asyncio.create_task(run_broadcasts(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        await stop_sync_tasks()
        try:
            await asyncio.wait_for(asyncio.gather(bot_task, broadcast_task), timeout=30)
        except asyncio.TimeoutError:
            logger.warning("telegram bots did not stop in time")


app = FastAPI(title="املاک سعادت‌آباد", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
async def handle_app_error(_, exc: AppError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.get("/api/health", response_model=HealthOut)
def health(db: Session = Depends(get_db)) -> HealthOut:
    return HealthOut(
        ok=True,
        bot_configured=db.scalar(select(OfficeTelegramBot.office_id).filter_by(enabled=True).limit(1)) is not None,
        archive_configured=bool(settings.telegram_archive_chat_id.strip()),
    )


app.include_router(auth.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(kashano.router, prefix="/api")
app.include_router(telegram_audience.router, prefix="/api")
app.include_router(listings.router, prefix="/api")
