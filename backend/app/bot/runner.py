import asyncio
import logging
import os
import time
from contextlib import contextmanager, suppress

from sqlalchemy import select, update
from telegram import Bot, BotCommand, Update
from telegram.error import Conflict, InvalidToken, NetworkError
from telegram.ext import Application

from app.bot.handlers import cancel_search_deliveries, register_handlers
from app.config import DATA_DIR, settings
from app.database import SessionLocal
from app.models import OfficeTelegramBot
from app.services.archive import set_bot
from app.services.telegram_bots import telegram_request, token_cipher

logger = logging.getLogger(__name__)


def configure_telegram_logging() -> None:
    # HTTPX request URLs and Telegram exception details can contain credentials.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(logging.CRITICAL)


@contextmanager
def _polling_lock():
    with (DATA_DIR / "telegram-polling.lock").open("a+b") as lock:
        lock.seek(0, 2)
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True  # Closing the file releases the lock, including after process exit.


def _enabled_bots() -> dict[int, str]:
    with SessionLocal() as db:
        return dict(db.execute(select(OfficeTelegramBot.office_id, OfficeTelegramBot.encrypted_token)
                               .where(OfficeTelegramBot.enabled.is_(True))).all())


def _set_status(office_id: int, credential: str, status: str, error: str | None = None):
    with SessionLocal.begin() as db:
        db.execute(update(OfficeTelegramBot).filter_by(office_id=office_id, encrypted_token=credential, enabled=True)
                   .values(status=status, last_error=error, checked_at=int(time.time())))


async def _pause(stop_event: asyncio.Event, seconds: int) -> None:
    with suppress(asyncio.TimeoutError):
        await asyncio.wait_for(stop_event.wait(), seconds)


async def _run_archive(stop_event: asyncio.Event) -> None:
    token = settings.telegram_bot_token.strip()
    if not token:
        return
    while not stop_event.is_set():
        try:
            async with Bot(token, request=telegram_request(read_timeout=90)) as bot:
                set_bot(bot)
                try:
                    await stop_event.wait()
                finally:
                    set_bot(None)
        except Exception as exc:
            logger.warning("Telegram archive unavailable (%s)", type(exc).__name__)
            await _pause(stop_event, 15)


def _runtime_error(exc: Exception) -> str:
    if isinstance(exc, InvalidToken):
        return "تلگرام توکن ربات را تأیید نکرد. توکن جدید را ثبت کنید."
    if isinstance(exc, Conflict):
        return "این ربات در سرویس دیگری فعال است یا وب‌هوک دارد."
    if isinstance(exc, NetworkError):
        return "ارتباط با تلگرام قطع شد. سامانه دوباره تلاش می‌کند."
    return "راه‌اندازی ربات انجام نشد. سامانه دوباره تلاش می‌کند."


async def _poll_office(office_id: int, credential: str, stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        application = None
        try:
            _set_status(office_id, credential, "starting")
            token = token_cipher().decrypt(credential.encode()).decode()
            application = (Application.builder().token(token)
                           .request(telegram_request(read_timeout=60))
                           .get_updates_request(telegram_request(read_timeout=40)).build())
            register_handlers(application, office_id)
            await application.initialize()
            if (await application.bot.get_webhook_info()).url:
                raise Conflict("Webhook already configured")
            if stop_event.is_set():
                break
            await application.bot.set_my_commands([BotCommand("start", "شروع دوباره"), BotCommand("continue", "ادامه")])
            await application.start()
            failure: Exception | None = None
            wake = asyncio.Event()

            def on_poll_error(exc):
                nonlocal failure
                failure = exc
                wake.set()

            assert application.updater is not None
            await application.updater.start_polling(
                allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
                drop_pending_updates=False, bootstrap_retries=0, error_callback=on_poll_error,
            )
            logger.info("Telegram polling started for office %s", office_id)
            while not stop_event.is_set() and failure is None:
                _set_status(office_id, credential, "running")
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(wake.wait(), 2)
            if failure is not None:
                raise failure
        except Exception as exc:
            _set_status(office_id, credential, "error", _runtime_error(exc))
            logger.warning("Telegram office %s unavailable (%s)", office_id, type(exc).__name__)
        finally:
            if application is not None:
                try:
                    if application.updater is not None and application.updater.running:
                        await application.updater.stop()
                    if application.running:
                        cancel_search_deliveries(application)
                        await application.stop()
                    await application.shutdown()
                except Exception as exc:
                    logger.warning("Telegram shutdown for office %s (%s)", office_id, type(exc).__name__)
        await _pause(stop_event, 15)


async def run_bot(stop_event: asyncio.Event) -> None:
    with _polling_lock() as acquired:
        if not acquired:
            logger.warning("Telegram polling already has a worker")
            return
        archive = asyncio.create_task(_run_archive(stop_event))
        workers: dict[int, tuple[str, asyncio.Event, asyncio.Task]] = {}
        try:
            while not stop_event.is_set():
                try:
                    desired = _enabled_bots()
                except Exception as exc:
                    logger.warning("Could not load Telegram settings (%s)", type(exc).__name__)
                    await _pause(stop_event, 3)
                    continue
                retiring = []
                for office_id, (credential, stop, task) in list(workers.items()):
                    if desired.get(office_id) != credential or task.done():
                        stop.set()
                        retiring.append(task)
                        del workers[office_id]
                if retiring:
                    await asyncio.gather(*retiring, return_exceptions=True)
                for office_id, credential in desired.items():
                    if office_id not in workers and not stop_event.is_set():
                        stop = asyncio.Event()
                        workers[office_id] = (credential, stop, asyncio.create_task(_poll_office(office_id, credential, stop)))
                await _pause(stop_event, 2)
        finally:
            stop_event.set()
            for _, stop, _ in workers.values():
                stop.set()
            await asyncio.gather(archive, *(task for _, _, task in workers.values()), return_exceptions=True)
