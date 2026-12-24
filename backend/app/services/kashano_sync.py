"""Per-office Kashano configuration and transactional listing reconciliation."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from time import time
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import SessionLocal, write_transaction
from app.errors import AppError
from app.models import Agent, KashanoConnection, Listing, Office
from app.security import local_secret
from app.services.archive import archive_configured, archive_images
from app.services.kashano import KASHANO_URL, KashanoListing, format_start_date, jalali_date, normalize_kashano_url
from app.services.kashano_browser import read_snapshot
from app.services.listings import _unique_code, listing_content_changed, visible_image_urls
from app.services.llm import compose_listing_text, get_listing_description_template, rewrite_description
from app.utils import TEHRAN, format_jalali, normalize_registered_mobile

logger = logging.getLogger(__name__)
LEASE_SECONDS = 900
SOURCE = "kashano"
_tasks: set[asyncio.Task] = set()


class KashanoSettingsIn(BaseModel):
    url: str = Field(max_length=500)
    username: str = Field(max_length=32)
    password: SecretStr | None = None
    start_date: str = Field(max_length=10)
    consultant_id: int | None = None


class KashanoReport(BaseModel):
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    skipped: int = 0
    failed: int = 0
    image_warnings: int = 0
    llm_warnings: int = 0
    total: int = 0
    duration_seconds: int = 0
    complete: bool = False
    errors: list[str] = Field(default_factory=list)
    skipped_types: list[str] = Field(default_factory=list)


class KashanoStatus(BaseModel):
    url: str = KASHANO_URL
    username: str = ""
    password_saved: bool = False
    start_date: str = ""
    consultant_id: int | None = None
    running: bool = False
    phase: str = "idle"
    progress: int = 0
    total: int = 0
    active_count: int = 0
    message: str = ""
    last_sync_at: str | None = None
    report: KashanoReport | None = None


def _cipher() -> Fernet:
    return Fernet(local_secret("kashano-credential-key") + "=")


def _is_running(row: KashanoConnection) -> bool:
    return bool(row.sync_id and row.lease_until > time())


def _lock_row(db: Session, owner: int) -> KashanoConnection | None:
    # Lock the parent first so the first configuration and first sync cannot race.
    if db.get(Office, owner, with_for_update=True) is None:
        raise AppError("دفتر املاک پیدا نشد.", 404)
    return db.get(KashanoConnection, owner, with_for_update=True)


def _assert_idle(row: KashanoConnection | None) -> None:
    if row and _is_running(row):
        raise AppError("بروزرسانی کاشانو هنوز در حال اجراست.", 409)


def _contact(db: Session, owner: int, consultant_id: int | None) -> tuple[str, str]:
    if consultant_id is not None:
        agent = db.get(Agent, consultant_id)
        if not agent or agent.office_id != owner or not agent.is_active:
            raise AppError("مشاور مسئول فعال این دفتر را انتخاب کنید.", 400)
        return agent.name, agent.phone
    office = db.get(Office, owner)
    if not office or not office.admin_phones:
        raise AppError("برای فایل‌های کاشانو یک مشاور مسئول انتخاب کنید.", 400)
    return office.name, office.admin_phones[0]


def status(owner: int) -> KashanoStatus:
    with SessionLocal() as db:
        row = db.get(KashanoConnection, owner)
        count = db.scalar(select(func.count(Listing.id)).filter_by(office_id=owner, source=SOURCE)) or 0
        if not row:
            return KashanoStatus(active_count=count)
        running = _is_running(row)
        interrupted = bool(row.sync_id and not running)
        return KashanoStatus(
            url=row.url, username=row.username, password_saved=bool(row.encrypted_password),
            start_date=format_start_date(row.start_date), consultant_id=row.consultant_id,
            running=running, phase="failed" if interrupted else row.phase, progress=row.progress, total=row.total,
            active_count=count, message="بروزرسانی کاشانو متوقف شده یا کامل نشده است." if interrupted else row.message,
            last_sync_at=format_jalali(row.last_sync_at) if row.last_sync_at else None,
            report=KashanoReport.model_validate(row.last_report) if row.last_report else None,
        )


def save_settings(owner: int, body: KashanoSettingsIn) -> KashanoStatus:
    try:
        url = normalize_kashano_url(body.url)
        username = normalize_registered_mobile(body.username)
    except ValueError as exc:
        raise AppError("آدرس کاشانو یا شماره موبایل معتبر نیست.", 400) from exc
    start = jalali_date(body.start_date)
    if start > datetime.now(TEHRAN).date():
        raise AppError("تاریخ شروع نمی‌تواند بعد از امروز باشد.", 400)
    password = body.password.get_secret_value() if body.password is not None else ""
    if len(password) > 256:
        raise AppError("رمز حساب کاشانو بیش از حد طولانی است.", 400)
    with SessionLocal() as db, write_transaction(db):
        row = _lock_row(db, owner)
        _assert_idle(row)
        _contact(db, owner, body.consultant_id)
        if not row:
            row = KashanoConnection(office_id=owner, username=username)
            db.add(row)
        if not password and (not row.encrypted_password or row.username != username):
            raise AppError("رمز حساب کاشانو را وارد کنید.", 400)
        if password:
            row.encrypted_password = _cipher().encrypt(password.encode()).decode()
        row.url, row.username, row.start_date = url, username, start
        row.consultant_id = body.consultant_id
        if row.sync_id:
            row.sync_id, row.lease_until, row.phase = "", 0, "failed"
    return status(owner)


def delete_data(owner: int) -> KashanoStatus:
    with SessionLocal() as db, write_transaction(db):
        row = _lock_row(db, owner)
        _assert_idle(row)
        db.query(Listing).filter_by(office_id=owner, source=SOURCE).delete(synchronize_session=False)
        if row:
            row.last_sync_at = None
            row.last_report = None
            row.sync_id, row.lease_until, row.progress, row.total = "", 0, 0, 0
            row.phase, row.message = "idle", ""
    return status(owner)


def _owned_row(db: Session, owner: int, run_id: str) -> KashanoConnection:
    row = _lock_row(db, owner)
    if row is None or row.sync_id != run_id or not _is_running(row):
        raise AppError("نشست بروزرسانی کاشانو منقضی شده است.", 409)
    return row


def _progress(owner: int, run_id: str, phase: str, done: int, total: int, message: str) -> None:
    with SessionLocal() as db, write_transaction(db):
        row = _owned_row(db, owner, run_id)
        row.lease_until = int(time()) + LEASE_SECONDS
        row.phase, row.progress, row.total, row.message = phase, done, total, message


async def start_sync(owner: int) -> KashanoStatus:
    with SessionLocal() as db, write_transaction(db):
        row = _lock_row(db, owner)
        _assert_idle(row)
        if not row or not row.username or not row.encrypted_password or not row.start_date:
            raise AppError("ابتدا لینک، حساب و تاریخ شروع کاشانو را ثبت کنید.", 400)
        _contact(db, owner, row.consultant_id)
        run_id = uuid4().hex
        row.sync_id, row.lease_until = run_id, int(time()) + LEASE_SECONDS
        row.phase, row.progress, row.total, row.message = "login", 0, 0, "در حال ورود به کاشانو…"
    task = asyncio.create_task(_run(owner, run_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return status(owner)


@dataclass
class Prepared:
    item: KashanoListing
    structured: str
    file_ids: list[str]
    llm_used: bool
    changed: bool


def _ref(identity: str) -> str:
    return f"kashano:{identity}"


def _existing_listings(db: Session, owner: int) -> dict[str, Listing]:
    return {row.divar_token: row for row in db.query(Listing).filter_by(office_id=owner, source=SOURCE).all()}


async def _prepare(owner: int, run_id: str, items: list[KashanoListing], report: KashanoReport, contact) -> list[Prepared]:
    with SessionLocal() as db:
        existing = _existing_listings(db, owner)
        template = get_listing_description_template(db, owner)
        db.expunge_all()
    result: list[Prepared] = []
    for index, item in enumerate(items, 1):
        _progress(owner, run_id, "processing", index - 1, len(items), "در حال آماده‌سازی آگهی‌ها…")
        post = item.post
        old = existing.get(_ref(item.identity))
        urls = visible_image_urls(post)
        content_changed = (old is None or listing_content_changed(old, post) or old.raw_description != post.description
                           or old.llm_used != bool(template.llm_enabled and post.description.strip()))
        changed = content_changed or (old is not None and (
            old.source_code != item.code or old.source_date != item.date or
            (old.consultant_name, old.consultant_phone) != contact
        ))
        if content_changed:
            rewritten, used = await rewrite_description(post.description, template)
            if template.llm_enabled and post.description.strip() and not used:
                report.llm_warnings += 1
            structured = compose_listing_text(post, rewritten)
        else:
            structured, used = old.structured_text, old.llm_used
        file_ids = list(old.image_file_ids or []) if old and list(old.image_urls or []) == urls else []
        if urls and archive_configured() and len(file_ids) < len(urls):
            try:
                archived = await archive_images(urls)
                if len(archived) >= len(file_ids):
                    file_ids = archived
                changed |= bool(old and file_ids != list(old.image_file_ids or []))
            except Exception:
                logger.warning("Kashano image archive failed")
            if len(file_ids) < len(urls):
                report.image_warnings += 1
        result.append(Prepared(item, structured, file_ids, used, changed))
    return result


def _import_agent(db: Session, owner: int) -> Agent:
    agent = db.query(Agent).filter_by(office_id=owner, phone="kashano").one_or_none()
    if agent is None:
        agent = Agent(office_id=owner, phone="kashano", name="ورود کاشانو", is_active=False)
        db.add(agent)
        db.flush()
    return agent


def _apply(owner: int, run_id: str, prepared: list[Prepared], observed: set[str], report: KashanoReport, contact, started: float) -> None:
    with SessionLocal() as db, write_transaction(db):
        config = _owned_row(db, owner, run_id)
        old_rows = _existing_listings(db, owner)
        agent = _import_agent(db, owner) if prepared else None
        for entry in prepared:
            item, post = entry.item, entry.item.post
            ref = _ref(item.identity)
            row = old_rows.pop(ref, None)
            if row is None:
                row = Listing(office_id=owner, agent_id=agent.id, source=SOURCE, divar_token=ref,
                              unique_code=_unique_code(db), title=post.title,
                              divar_url=f"{KASHANO_URL}leads/?kashano=1&leadCode={item.code}")
                db.add(row)
                report.added += 1
            elif entry.changed:
                report.updated += 1
            else:
                report.unchanged += 1
                continue
            row.source_code, row.source_date = item.code, item.date
            row.divar_url = f"{KASHANO_URL}leads/?kashano=1&leadCode={item.code}"
            row.title, row.area, row.price = post.title[:300], post.area, post.price
            row.bedrooms, row.building_year, row.category, row.deal_type = post.bedrooms, post.building_year, post.category, post.deal_type
            row.deposit, row.rent = post.deposit, post.rent
            row.deposit_min, row.deposit_max, row.rent_min, row.rent_max = post.deposit_min, post.deposit_max, post.rent_min, post.rent_max
            row.rent_convertible = post.rent_convertible
            row.raw_description, row.llm_used = post.description, entry.llm_used
            # Existing unchanged text already includes its code.
            code_line = f"کد: {row.unique_code}"
            row.structured_text = entry.structured if entry.structured.rstrip().endswith(code_line) else f"{entry.structured}\n\n{code_line}"
            row.image_urls, row.image_file_ids = visible_image_urls(post), entry.file_ids
            row.consultant_name, row.consultant_phone = contact
            db.flush()
        active_refs = {_ref(identity) for identity in observed}
        for ref, row in old_rows.items():
            if ref not in active_refs:
                db.delete(row)
                report.removed += 1
        report.complete = True
        report.duration_seconds = int(time() - started)
        config.last_sync_at = datetime.now(timezone.utc)
        config.last_report = report.model_dump()
        config.sync_id, config.lease_until, config.phase = "", 0, "completed"
        config.progress, config.total = len(prepared), len(prepared)
        config.message = "بروزرسانی کاشانو با موفقیت انجام شد."


def _fail(owner: int, run_id: str, report: KashanoReport, message: str, started: float) -> None:
    with SessionLocal() as db, write_transaction(db):
        row = _lock_row(db, owner)
        if row is None or row.sync_id != run_id:
            return
        report.complete = False
        report.total = max(report.total, row.total, row.progress)
        report.added = report.updated = report.unchanged = report.removed = 0
        report.failed += 1
        report.errors.append(message)
        report.duration_seconds = int(time() - started)
        row.last_report = report.model_dump()
        row.sync_id, row.lease_until, row.phase = "", 0, "failed"
        row.message = message


async def _heartbeat(owner: int, run_id: str) -> None:
    while True:
        await asyncio.sleep(45)
        try:
            with SessionLocal() as db, write_transaction(db):
                row = _owned_row(db, owner, run_id)
                row.lease_until = int(time()) + LEASE_SECONDS
        except AppError:
            return
        except Exception as exc:
            logger.warning("Kashano sync heartbeat failed (%s)", type(exc).__name__)


async def _run(owner: int, run_id: str) -> None:
    started = time()
    report = KashanoReport()
    heartbeat = asyncio.create_task(_heartbeat(owner, run_id))
    try:
        with SessionLocal() as db:
            config = db.get(KashanoConnection, owner)
            username, start = config.username, config.start_date
            contact = _contact(db, owner, config.consultant_id)
            try:
                password = _cipher().decrypt(config.encrypted_password.encode()).decode()
            except (InvalidToken, ValueError) as exc:
                raise AppError("رمز کاشانو قابل خواندن نیست. تنظیمات حساب را دوباره ثبت کنید.", 400) from exc
        snapshot = await read_snapshot(username, password, start,
            lambda phase, done, total, message: _progress(owner, run_id, phase, done, total, message))
        items = snapshot.items
        report.total, report.skipped = len(snapshot.identities), len(snapshot.identities) - len(items)
        report.skipped_types = snapshot.skipped_types
        if len({item.identity for item in items}) != len(items) or any(item.identity not in snapshot.identities for item in items):
            raise AppError("شناسه‌های تکراری در پاسخ کاشانو مشاهده شد؛ بروزرسانی ناتمام ماند.", 502)
        prepared = await _prepare(owner, run_id, items, report, contact)
        _apply(owner, run_id, prepared, snapshot.identities, report, contact, started)
    except asyncio.CancelledError:
        _fail(owner, run_id, report, "بروزرسانی کاشانو متوقف شد.", started)
        raise
    except AppError as exc:
        _fail(owner, run_id, report, exc.message, started)
    except Exception as exc:
        logger.error("Kashano sync failed (%s)", type(exc).__name__)
        _fail(owner, run_id, report, "بروزرسانی کاشانو کامل نشد. دوباره تلاش کنید.", started)
    finally:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)


async def stop_sync_tasks() -> None:
    tasks = list(_tasks)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
