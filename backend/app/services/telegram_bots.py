import re
from time import time
from typing import NamedTuple

from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from telegram import Bot
from telegram.error import InvalidToken, NetworkError, TelegramError
from telegram.request import HTTPXRequest

from app.config import settings
from app.database import write_transaction
from app.models import Office, OfficeTelegramBot, SuperadminAuditEvent
from app.schemas import OfficeTelegramSettings, OfficeTelegramUpdate
from app.security import local_secret

TOKEN_PATTERN = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,128}")
RUNNER_TIMEOUT = 30


class TelegramCredential(NamedTuple):
    bot_id: int
    name: str
    username: str
    encrypted_token: str


def telegram_request(*, read_timeout: int = 30, connect_timeout: int = 10) -> HTTPXRequest:
    return HTTPXRequest(
        proxy=settings.telegram_proxy.strip() or None,
        connection_pool_size=8,
        connect_timeout=connect_timeout,
        read_timeout=read_timeout,
        write_timeout=30,
        media_write_timeout=90,
        pool_timeout=10,
    )


def token_cipher() -> Fernet:
    # local_secret generates 32 random bytes, URL-safe base64 without padding.
    return Fernet(local_secret("telegram-token-key") + "=")


def telegram_settings(config: OfficeTelegramBot | None) -> OfficeTelegramSettings:
    if config is None:
        return OfficeTelegramSettings()
    status = config.status if config.enabled else "stopped"
    if config.enabled and config.checked_at < int(time()) - RUNNER_TIMEOUT:
        status = "waiting"
    return OfficeTelegramSettings(
        enabled=config.enabled, name=config.name, username=config.username, status=status,
        last_error=config.last_error if status == "error" else None,
    )


async def identify_bot(token: str) -> tuple[int, str, str]:
    if not TOKEN_PATTERN.fullmatch(token):
        raise HTTPException(400, "توکن ربات تلگرام معتبر نیست.")
    bot = Bot(token, request=telegram_request())
    try:
        async with bot:
            identity = bot.bot
            if not identity.is_bot or not identity.username:
                raise HTTPException(400, "نام کاربری ربات از تلگرام دریافت نشد.")
            if (await bot.get_webhook_info()).url:
                raise HTTPException(409, "این ربات به یک وب‌هوک فعال متصل است.")
            return identity.id, identity.full_name, identity.username
    except InvalidToken:
        raise HTTPException(400, "تلگرام توکن ربات را تأیید نکرد.") from None
    except NetworkError:
        raise HTTPException(503, "ارتباط با تلگرام برقرار نشد. دوباره تلاش کنید.") from None
    except TelegramError:
        raise HTTPException(502, "بررسی مشخصات ربات در تلگرام انجام نشد.") from None


async def prepare_telegram_credential(secret: SecretStr | None) -> TelegramCredential | None:
    token = secret.get_secret_value().strip() if secret is not None else ""
    if not token:
        return None
    bot_id, name, username = await identify_bot(token)
    return TelegramCredential(bot_id, name, username, token_cipher().encrypt(token.encode()).decode())


def register_office_telegram(
    db: Session, config: OfficeTelegramBot, credential: TelegramCredential, enabled: bool, actor: str,
) -> None:
    owner = db.scalar(select(OfficeTelegramBot.office_id).filter_by(bot_id=credential.bot_id))
    if owner is not None and owner != config.office_id:
        raise HTTPException(409, "این ربات قبلاً به دفتر دیگری متصل شده است.")
    config.bot_id = credential.bot_id
    config.name = credential.name
    config.username = credential.username
    config.encrypted_token = credential.encrypted_token
    db.add(config)
    _update_telegram_status(db, config, enabled, actor)
    try:
        db.flush([config])
    except IntegrityError:
        raise HTTPException(409, "این ربات قبلاً به دفتر دیگری متصل شده است.") from None


def _update_telegram_status(db: Session, config: OfficeTelegramBot, enabled: bool, actor: str) -> None:
    config.enabled = enabled
    config.status = "waiting" if enabled else "stopped"
    config.last_error = None
    config.checked_at = 0
    db.add(SuperadminAuditEvent(actor=actor, action="office_telegram_updated", office_id=config.office_id))


async def save_office_telegram(
    db: Session, office_id: int, body: OfficeTelegramUpdate, actor: str,
) -> OfficeTelegramSettings:
    credential = await prepare_telegram_credential(body.token)
    with write_transaction(db):
        if db.get(Office, office_id, with_for_update=True) is None:
            raise HTTPException(404, "دفتر پیدا نشد.")
        config = db.get(OfficeTelegramBot, office_id, with_for_update=True)
        if credential is not None:
            config = config or OfficeTelegramBot(office_id=office_id)
            register_office_telegram(db, config, credential, body.enabled, actor)
        elif config is None and body.enabled:
            raise HTTPException(400, "توکن ربات را وارد کنید.")
        elif config is not None and config.enabled != body.enabled:
            _update_telegram_status(db, config, body.enabled, actor)
        return telegram_settings(config)
