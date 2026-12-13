import asyncio
import logging
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass
from hashlib import sha256
from time import time

from cryptography.fernet import InvalidToken as InvalidEncryptedToken
from fastapi import HTTPException
from sqlalchemy import func, insert, literal, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from telegram.error import InvalidToken, NetworkError, RetryAfter, TelegramError

from app.database import SessionLocal, write_transaction
from app.models import OfficeTelegramBot, TelegramAudienceMember, TelegramBroadcast, TelegramBroadcastRecipient
from app.schemas import TelegramBroadcastIn, TelegramBroadcastOut
from app.services.telegram_audience import confirmed_audience
from app.services.telegram_messages import BotIdentityMismatch, deliver_text, open_office_bot

logger = logging.getLogger(__name__)

ACTIVE = ("queued", "running")
CLAIM_SECONDS = 120
SEND_INTERVAL = 0.15
BOT_UNAVAILABLE = "ارسال متوقف شد. وضعیت ربات دفتر را بررسی کنید."


def latest_broadcast(db: Session, office: int) -> TelegramBroadcastOut | None:
    job = db.scalar(
        select(TelegramBroadcast).filter_by(office_id=office)
        .order_by(TelegramBroadcast.created_at.desc(), TelegramBroadcast.id.desc()).limit(1)
    )
    return TelegramBroadcastOut.model_validate(job) if job else None


def _existing_broadcast(job: TelegramBroadcast, office: int, admin: str, body: TelegramBroadcastIn, digest: str):
    if (job.office_id, job.admin_access_id, job.bot_id, job.text_digest, job.total) != (
        office, admin, int(body.bot_id), digest, body.recipient_count,
    ):
        raise HTTPException(409, "این شناسهٔ ارسال قبلاً برای پیام دیگری استفاده شده است.")
    return TelegramBroadcastOut.model_validate(job)


def queue_broadcast(db: Session, office: int, admin: str, body: TelegramBroadcastIn) -> TelegramBroadcastOut:
    request_id = str(body.request_id)
    digest = sha256(body.text.encode()).hexdigest()
    existing = db.get(TelegramBroadcast, request_id)
    if existing is not None:
        return _existing_broadcast(existing, office, admin, body, digest)

    config = db.get(OfficeTelegramBot, office, with_for_update=True)
    if config is None or not config.enabled:
        raise HTTPException(409, "ربات این دفتر فعال نیست.")
    if config.bot_id != int(body.bot_id):
        raise HTTPException(409, "ربات دفتر تغییر کرده است. فهرست کاربران را تازه‌سازی کنید.")

    job = TelegramBroadcast(
        id=request_id, office_id=office, bot_id=config.bot_id, admin_access_id=admin,
        message_text=body.text, text_digest=digest, total=body.recipient_count, status="queued", available_at=time(),
    )
    try:
        db.add(job)
        db.flush()
        targets = confirmed_audience(office, config.bot_id).with_only_columns(
            literal(request_id), TelegramAudienceMember.telegram_user_id, literal("pending"),
        )
        db.execute(insert(TelegramBroadcastRecipient).from_select(
            ["broadcast_id", "telegram_user_id", "status"], targets,
        ))
        total = db.scalar(select(func.count()).select_from(TelegramBroadcastRecipient).filter_by(broadcast_id=request_id))
        if total != body.recipient_count:
            db.rollback()
            raise HTTPException(409, "تعداد گیرندگان تغییر کرده است. فهرست را تازه‌سازی و دوباره تأیید کنید.")
        result = TelegramBroadcastOut.model_validate(job)
        db.commit()
        return result
    except IntegrityError:
        db.rollback()
        existing = db.get(TelegramBroadcast, request_id)
        if existing is not None:
            return _existing_broadcast(existing, office, admin, body, digest)
        raise HTTPException(409, "یک ارسال گروهی برای این دفتر در صف یا در حال انجام است.") from None


@dataclass(frozen=True)
class Delivery:
    broadcast_id: str
    telegram_user_id: int
    bot_id: int
    encrypted_token: str
    chat_id: int
    text: str


def _finish(job: TelegramBroadcast, status: str, detail: str | None = None) -> None:
    job.status = status
    job.detail = detail
    job.message_text = ""


def _claim_delivery() -> Delivery | None:
    now = time()
    with SessionLocal() as db, write_transaction(db):
        job = db.scalar(
            select(TelegramBroadcast).where(
                TelegramBroadcast.status.in_(ACTIVE), TelegramBroadcast.available_at <= now,
            ).order_by(TelegramBroadcast.available_at, TelegramBroadcast.created_at)
            .limit(1).with_for_update(skip_locked=True)
        )
        if job is None:
            return None

        # A previous process may have sent the message before it stopped.
        stale = db.scalar(select(TelegramBroadcastRecipient).filter_by(broadcast_id=job.id, status="sending"))
        if stale is not None:
            stale.status = "unknown"
            job.unknown += 1
        if job.sent + job.failed + job.unknown == job.total:
            _finish(job, "completed")
            return None

        config = db.get(OfficeTelegramBot, job.office_id)
        if config is None or not config.enabled or config.bot_id != job.bot_id:
            _finish(job, "stopped", "ربات دفتر غیرفعال یا عوض شد. ارسال به گیرندگان باقی‌مانده متوقف شد.")
            return None

        target = db.scalar(
            select(TelegramBroadcastRecipient).filter_by(broadcast_id=job.id, status="pending")
            .order_by(TelegramBroadcastRecipient.telegram_user_id).limit(1)
        )
        member = db.get(TelegramAudienceMember, (job.office_id, target.telegram_user_id, job.bot_id))
        if member is None:
            target.status = "failed"
            job.failed += 1
            return None
        target.status = "sending"
        job.status = "running"
        job.available_at = now + CLAIM_SECONDS
        return Delivery(job.id, target.telegram_user_id, job.bot_id, config.encrypted_token, member.chat_id, job.message_text)


def _record_result(delivery: Delivery, status: str, *, delay: float = SEND_INTERVAL, detail: str | None = None) -> None:
    with SessionLocal() as db, write_transaction(db):
        job = db.get(TelegramBroadcast, delivery.broadcast_id, with_for_update=True)
        if job is None or job.status not in ACTIVE:
            return
        target = db.get(TelegramBroadcastRecipient, (job.id, delivery.telegram_user_id))
        if target is None or target.status != "sending":
            return  # The worker's claim expired and another worker resolved it.

        if status == "stopped":
            target.status = "pending"
            _finish(job, status, detail)
            return
        target.status = status
        if status == "sent":
            job.sent += 1
        elif status == "failed":
            job.failed += 1
        elif status == "unknown":
            job.unknown += 1
        if job.sent + job.failed + job.unknown == job.total:
            _finish(job, "completed")
        else:
            job.available_at = time() + delay
            job.detail = detail if status == "pending" else None


async def _pause(stop_event: asyncio.Event, seconds: float) -> None:
    with suppress(asyncio.TimeoutError):
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)


async def run_broadcasts(stop_event: asyncio.Event) -> None:
    credential = None
    bot = None
    async with AsyncExitStack() as stack:
        while not stop_event.is_set():
            try:
                delivery = await asyncio.to_thread(_claim_delivery)
                if delivery is None:
                    await _pause(stop_event, 0.5)
                    continue
                identity = (delivery.encrypted_token, delivery.bot_id)
                try:
                    if credential != identity or bot is None:
                        bot = None
                        await stack.aclose()
                        bot = await stack.enter_async_context(open_office_bot(*identity))
                        credential = identity
                    result = await deliver_text(bot, delivery.chat_id, delivery.text)
                except RetryAfter as exc:
                    await asyncio.to_thread(
                        _record_result, delivery, "pending", delay=max(float(exc.retry_after), 1),
                        detail="تلگرام موقتاً سرعت ارسال را محدود کرده است. ارسال خودکار ادامه پیدا می‌کند.",
                    )
                except NetworkError:
                    # Connecting the bot failed before invoking sendMessage.
                    await asyncio.to_thread(
                        _record_result, delivery, "pending", delay=15,
                        detail="ارتباط با تلگرام قطع شد. سامانه دوباره تلاش می‌کند.",
                    )
                except (BotIdentityMismatch, InvalidToken, InvalidEncryptedToken, TelegramError, ValueError, OSError):
                    bot = None
                    await asyncio.to_thread(_record_result, delivery, "stopped", detail=BOT_UNAVAILABLE)
                else:
                    await asyncio.to_thread(_record_result, delivery, result.status)
                await _pause(stop_event, SEND_INTERVAL)
            except Exception as exc:
                logger.warning("Telegram broadcast worker interrupted (%s)", type(exc).__name__)
                await _pause(stop_event, 3)
