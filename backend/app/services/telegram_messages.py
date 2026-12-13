from contextlib import asynccontextmanager
from datetime import timezone
from hashlib import sha256

from cryptography.fernet import InvalidToken as InvalidEncryptedToken
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from telegram import Bot
from telegram.error import BadRequest, Forbidden, InvalidToken, NetworkError, RetryAfter, TelegramError

from app.models import OfficeTelegramBot, TelegramAudienceMember, TelegramAudienceMessage, utcnow
from app.schemas import TelegramAudienceMessageIn, TelegramAudienceMessageOut
from app.services.telegram_bots import telegram_request, token_cipher

UNKNOWN = "تلگرام نتیجهٔ ارسال را تأیید نکرد. پیش از ارسال دوباره، وضعیت پیام را بررسی کنید."


def _receipt(record: TelegramAudienceMessage, admin: str, user: int, bot_id: int, digest: str):
    if (record.admin_access_id, record.telegram_user_id, record.bot_id, record.text_digest) != (admin, user, bot_id, digest):
        raise HTTPException(409, "این شناسهٔ ارسال قبلاً برای پیام دیگری استفاده شده است.")
    if record.status == "sending":
        started = record.created_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if (utcnow() - started).total_seconds() > 120:
            return TelegramAudienceMessageOut(status="unknown", detail=UNKNOWN)
    return TelegramAudienceMessageOut(status=record.status, detail=record.detail)


class BotIdentityMismatch(Exception):
    pass


@asynccontextmanager
async def open_office_bot(encrypted_token: str, bot_id: int):
    token = token_cipher().decrypt(encrypted_token.encode()).decode()
    async with Bot(token, request=telegram_request(read_timeout=15, connect_timeout=8)) as bot:
        if bot.id != bot_id:
            raise BotIdentityMismatch
        yield bot


async def deliver_text(bot: Bot, chat_id: int, text: str) -> TelegramAudienceMessageOut:
    try:
        await bot.send_message(chat_id=chat_id, text=text, disable_web_page_preview=True)
    except Forbidden:
        return TelegramAudienceMessageOut(status="failed", detail="ربات به این گفت‌وگو دسترسی ندارد. ممکن است کاربر آن را مسدود کرده باشد.")
    except BadRequest:
        return TelegramAudienceMessageOut(status="failed", detail="تلگرام پیام یا گفت‌وگوی گیرنده را نپذیرفت.")
    except (RetryAfter, InvalidToken):
        raise
    except NetworkError:
        return TelegramAudienceMessageOut(status="unknown", detail=UNKNOWN)
    except TelegramError:
        return TelegramAudienceMessageOut(status="failed", detail="تلگرام ارسال پیام را تأیید نکرد.")
    return TelegramAudienceMessageOut(status="sent")


async def _deliver(encrypted_token: str, bot_id: int, chat_id: int, text: str) -> TelegramAudienceMessageOut:
    try:
        async with open_office_bot(encrypted_token, bot_id) as bot:
            return await deliver_text(bot, chat_id, text)
    except BotIdentityMismatch:
        return TelegramAudienceMessageOut(status="failed", detail="هویت ربات دفتر تأیید نشد.")
    except (InvalidToken, InvalidEncryptedToken, ValueError, OSError):
        return TelegramAudienceMessageOut(status="failed", detail="ارتباط ربات دفتر با تلگرام نیاز به بررسی دارد.")
    except RetryAfter:
        return TelegramAudienceMessageOut(status="failed", detail="تلگرام موقتاً ارسال را محدود کرده است. کمی بعد دوباره تلاش کنید.")
    except NetworkError:
        return TelegramAudienceMessageOut(status="failed", detail="ارتباط با تلگرام برقرار نشد.")
    except TelegramError:
        return TelegramAudienceMessageOut(status="failed", detail="تلگرام ارسال پیام را تأیید نکرد.")


async def send_audience_message(
    db: Session, office: int, admin: str, user: int, body: TelegramAudienceMessageIn,
) -> TelegramAudienceMessageOut:
    key = (office, str(body.request_id))
    bot_id = int(body.bot_id)
    digest = sha256(body.text.encode()).hexdigest()
    existing = db.get(TelegramAudienceMessage, key)
    if existing is not None:
        return _receipt(existing, admin, user, bot_id, digest)

    config = db.get(OfficeTelegramBot, office)
    if config is None or not config.enabled:
        raise HTTPException(409, "ربات این دفتر فعال نیست.")
    if config.bot_id != bot_id:
        raise HTTPException(409, "ربات دفتر تغییر کرده است. فهرست کاربران را دوباره بارگذاری کنید.")
    audience = db.get(TelegramAudienceMember, (office, user, bot_id))
    if audience is None:
        raise HTTPException(404, "این کاربر در فهرست قابل ارسال ربات دفتر پیدا نشد.")
    encrypted_token, chat_id = config.encrypted_token, audience.chat_id
    record = TelegramAudienceMessage(
        office_id=office, request_id=key[1], admin_access_id=admin, bot_id=bot_id,
        telegram_user_id=user, text_digest=digest, status="sending",
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.get(TelegramAudienceMessage, key)
        if existing is None:
            raise
        return _receipt(existing, admin, user, bot_id, digest)

    result = await _deliver(encrypted_token, bot_id, chat_id, body.text)
    record.status = result.status
    record.detail = result.detail
    db.commit()
    return result
