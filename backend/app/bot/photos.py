import asyncio
import logging

import httpx
from sqlalchemy.exc import SQLAlchemyError
from telegram import Bot, InputMediaPhoto
from telegram.constants import MediaGroupLimit
from telegram.error import BadRequest, RetryAfter, TelegramError

from app.database import SessionLocal, write_transaction
from app.models import TelegramPhotoCache
from app.services.archive import _download, photo_from_archive

logger = logging.getLogger(__name__)


async def _photo(bot: Bot, office: int, reference: str, url: str, use_cache: bool) -> str | bytes | None:
    if reference:
        if use_cache:
            with SessionLocal() as db:
                cached = db.get(TelegramPhotoCache, (office, bot.id, reference))
                if cached is not None:
                    return cached.file_id
        archived = await photo_from_archive(bot, reference, reuse_file_id=use_cache)
        if archived:
            return archived
    if url:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            return await _download(client, url)
    return None


def _cache_photos(bot: Bot, office: int, photos, messages) -> None:
    uploads = [(reference, message.photo[-1].file_id)
               for (reference, content), message in zip(photos, messages)
               if reference and isinstance(content, bytes) and message.photo]
    if not uploads:
        return
    try:
        with SessionLocal() as db, write_transaction(db):
            for reference, file_id in uploads:
                row = db.get(TelegramPhotoCache, (office, bot.id, reference), with_for_update=True)
                if row is None:
                    db.add(TelegramPhotoCache(office_id=office, bot_id=bot.id, archive_file_id=reference, file_id=file_id))
                else:
                    row.file_id = file_id
    except SQLAlchemyError as exc:
        logger.warning("Could not cache Telegram photo (%s)", type(exc).__name__)


async def _deliver_photo_batch(bot: Bot, chat_id: int, photos: list[tuple[str, str | bytes]], **options):
    if len(photos) == 1:
        return [await bot.send_photo(chat_id, photos[0][1], **options)]
    return await bot.send_media_group(chat_id, [InputMediaPhoto(content) for _, content in photos])


async def _send_photo_batch(
    bot: Bot, office: int, chat_id: int, references: list[tuple[str, str]], **options,
) -> bool:
    for use_cache in (True, False):
        photos = []
        for reference, url in references:
            content = await _photo(bot, office, reference, url, use_cache)
            if content:
                photos.append((reference, content))
        if not photos:
            return False
        try:
            try:
                messages = await _deliver_photo_batch(bot, chat_id, photos, **options)
            except RetryAfter as exc:
                await asyncio.sleep(exc.retry_after + 1)
                messages = await _deliver_photo_batch(bot, chat_id, photos, **options)
        except BadRequest:
            if use_cache and any(isinstance(content, str) for _, content in photos):
                continue
            return False
        except TelegramError as exc:
            logger.warning("Telegram photo delivery failed (%s)", type(exc).__name__)
            return False
        _cache_photos(bot, office, photos, messages)
        return True
    return False


async def send_listing_photos(
    bot: Bot, office: int, chat_id: int, references: list[tuple[str, str]], **options,
) -> bool:
    sent = False
    batch_size = MediaGroupLimit.MAX_MEDIA_LENGTH
    for start in range(0, len(references), batch_size):
        batch = references[start:start + batch_size]
        if await _send_photo_batch(bot, office, chat_id, batch, **options):
            sent = True
    return sent


def listing_photo_references(file_ids: list[str], urls: list[str]) -> list[tuple[str, str]]:
    # Older uploads only stored successful file IDs. Their positions can be ambiguous.
    if len(file_ids) == len(urls):
        return list(zip(file_ids, urls))
    return [(value, "") for value in file_ids] or [("", url) for url in urls]
