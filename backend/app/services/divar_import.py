import asyncio
import copy
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.database import SessionLocal, office_id
from app.errors import AppError
from app.models import DivarConnection, Listing
from app.services.divar_panel import (
    colleague_rows,
    DivarLoginRequired,
    fetch_active_posts,
    fetch_public_url,
    match_colleague,
    name_key,
    refresh_colleagues,
)
from app.services.listings import import_agent, refresh_listing_content, register_listing
from app.utils import extract_divar_token

logger = logging.getLogger(__name__)


@dataclass
class SyncStatus:
    running: bool = False
    needs_login: bool = False
    colleagues_ready: bool = False
    total: int = 0
    completed: int = 0
    sent: int = 0
    skipped: int = 0
    removed: int = 0
    errors: list[str] = field(default_factory=list)
    message: str = ""
    phase: str = "idle"
    current_index: int = 0
    current_title: str = ""
    current_author: str = ""
    paused: bool = False
    list_ready: bool = False


def blank_sync_report() -> dict:
    return {
        "colleagues_added": [],
        "colleagues_removed": [],
        "colleague_phones": [],
        "colleague_renames": [],
        "ads_added": [],
        "ads_removed": [],
        "unchanged": 0,
        "consultant_changes": [],
        "spec_changes": [],
        "errors": [],
        "deletions_applied": False,
        "list_ready": False,
    }


def sync_result_note(complete: bool, done: int, total: int, listed: bool) -> str:
    if complete:
        return "کامل"
    if listed:
        return f"ناقص: بررسی لیست مشاوران و {done} آگهی از {total}"
    return "ناقص: بررسی لیست مشاوران"


async def _resolve_post(post, cookies: list, front_token: str) -> tuple[str, str]:
    url = await asyncio.to_thread(fetch_public_url, cookies, post.manage_token, front_token)
    token = extract_divar_token(url)
    if not token:
        raise AppError("توکن آگهی از لینک دیوار خوانده نشد.")
    return url, token


def apply_consultant_change(listing: Listing, author: str, people: list[tuple[str, str]]) -> bool:
    if name_key(listing.consultant_name) == name_key(author):
        return False
    name, phone = match_colleague(author, people)
    listing.consultant_name = name
    listing.consultant_phone = phone
    return True


def drop_listings_outside(db, tokens: set[str]) -> list[dict]:
    removed: list[dict] = []
    for row in db.query(Listing).filter_by(office_id=office_id(db), source="divar").all():
        if row.divar_token not in tokens:
            removed.append({"title": row.title or "آگهی", "consultant": row.consultant_name or ""})
            db.delete(row)
    return removed


class OfficeSync:
    def __init__(self, owner: int):
        self.office_id = owner
        self.status = SyncStatus()
        self.report = blank_sync_report()
        self.task: asyncio.Task | None = None
        self.lock = asyncio.Lock()
        self.gate = asyncio.Event()
        self.gate.set()
        self.generation = 0

    async def start_sync(self) -> SyncStatus:
        async with self.lock:
            if self.task is not None and not self.task.done() and self.status.running:
                return self.status
            previous = self.task
            if previous is not None and not previous.done():
                previous.cancel()
                self.gate.set()
                try:
                    await previous
                except (asyncio.CancelledError, Exception):
                    pass
            db = SessionLocal(info={"office_id": self.office_id})
            try:
                row = db.get(DivarConnection, self.office_id)
                if row is None or not row.cookies:
                    self._reset(needs_login=True, message="ورود به دیوار لازم است.")
                    return self.status
                if not row.business_token:
                    self._reset(message="اول لینک مدیریت همکاران را ثبت کنید.")
                    return self.status
            finally:
                db.close()
            self.generation += 1
            generation = self.generation
            self._reset(running=True, message="در حال بررسی لیست مشاوران", phase="colleagues")
            self.task = asyncio.create_task(self._run(generation))
            return self.status

    def pause_sync(self) -> SyncStatus:
        if self.status.running:
            self.status.paused = True
            self.gate.clear()
        return self.status

    def resume_sync(self) -> SyncStatus:
        if self.status.running and self.status.paused:
            self.status.paused = False
            self.gate.set()
        return self.status

    def save_sync_mark(self, complete: bool, done: int, total: int, listed: bool) -> None:
        payload = copy.deepcopy(self.report)
        payload["list_ready"] = listed
        db = SessionLocal(info={"office_id": self.office_id})
        try:
            row = db.get(DivarConnection, self.office_id)
            if row is None:
                return
            row.last_sync_at = datetime.now(timezone.utc)
            row.last_sync_complete = complete
            row.last_sync_done = done
            row.last_sync_total = total
            row.last_sync_listed = listed
            row.last_sync_report = payload
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("sync result was not stored")
        finally:
            db.close()

    def cancel_sync(self) -> SyncStatus:
        if self.status.running:
            self.save_sync_mark(False, self.status.completed, self.status.total, self.status.list_ready)
        self.generation += 1
        self.status.running = False
        self.status.paused = False
        self.status.phase = "idle"
        self.status.message = ""
        self.status.current_index = 0
        self.status.current_title = ""
        self.status.current_author = ""
        self.gate.set()
        if self.task is not None and not self.task.done():
            self.task.cancel()
        return self.status

    async def _wait_if_paused(self, generation: int | None = None) -> None:
        expected = self.generation if generation is None else generation
        await self.gate.wait()
        if expected != self.generation:
            raise asyncio.CancelledError

    def _reset(self, **kwargs) -> None:
        self.gate.set()
        self.status = SyncStatus(**kwargs)
        self.report = blank_sync_report()

    async def _run(self, generation: int) -> None:
        try:
            await asyncio.to_thread(self._sync_colleagues)
            if generation != self.generation:
                return
            self.status.colleagues_ready = True
            self.status.message = "لیست مشاوران بررسی شد"
            await self._wait_if_paused(generation)
            await asyncio.sleep(1.2)
            await self._wait_if_paused(generation)
            self.status.phase = "counting"
            self.status.message = "در حال خواندن آگهی‌های فعال"
            await self._wait_if_paused(generation)
            cookies, front_token, posts_ready = await asyncio.to_thread(self._session_flags)
            if not posts_ready:
                await asyncio.to_thread(self.save_sync_mark, False, 0, 0, False)
                self.status.phase = "done"
                self.status.message = "بررسی لیست مشاوران. لینک آگهی‌ها ثبت نشده است."
                self.status.running = False
                self.status.paused = False
                return
            await self._wait_if_paused(generation)
            posts = await asyncio.to_thread(fetch_active_posts, cookies, front_token)
            if generation != self.generation:
                return
            self.status.list_ready = True
            self.status.total = len(posts)
            self.status.phase = "sending"
            self.status.message = ""
            people = await asyncio.to_thread(self._colleague_pairs)
            kept: set[str] = set()
            catalog_complete = True
            for index, post in enumerate(posts, start=1):
                await self._wait_if_paused(generation)
                self.status.current_index = index
                self.status.current_title = post.title
                self.status.current_author = post.author
                try:
                    url, token = await _resolve_post(post, cookies, front_token)
                except DivarLoginRequired:
                    raise
                except asyncio.CancelledError:
                    raise
                except AppError as exc:
                    catalog_complete = False
                    self._remember_error(post.title, exc.message)
                    continue
                except Exception:
                    logger.exception("divar post resolve failed")
                    catalog_complete = False
                    self._remember_error(post.title, "شناسهٔ این آگهی از دیوار خوانده نشد.")
                    continue
                kept.add(token)
                try:
                    outcome = await self._import_resolved(post, people, url, token)
                except DivarLoginRequired:
                    raise
                except asyncio.CancelledError:
                    raise
                except AppError as exc:
                    self._remember_error(post.title, exc.message)
                    continue
                except Exception:
                    logger.exception("divar post import failed")
                    self._remember_error(post.title, "ارسال این آگهی انجام نشد.")
                    continue
                if outcome == "sent":
                    self.status.sent += 1
                else:
                    self.status.skipped += 1
                self.status.completed = self.status.sent + self.status.skipped
            if generation != self.generation:
                return
            if catalog_complete:
                removed_rows = await asyncio.to_thread(self.retain_active_listings, kept)
                self.report["ads_removed"] = removed_rows
                self.report["deletions_applied"] = True
                self.status.removed = len(removed_rows)
            else:
                self._remember_error("حذف آگهی‌ها", "چون خواندن بعضی آگهی‌ها ناتمام ماند، آگهی قبلی از بات حذف نشد.", report=False)
            await asyncio.to_thread(self.save_sync_mark, catalog_complete, self.status.completed, self.status.total, True)
            self.status.current_index = 0
            self.status.current_title = ""
            self.status.current_author = ""
            self.status.phase = "done"
            self.status.message = ""
            self.status.paused = False
            self.status.running = False
        except asyncio.CancelledError:
            if generation == self.generation:
                self.status.running = False
                self.status.paused = False
                self.status.phase = "idle"
                self.status.message = ""
                self.status.current_index = 0
                self.status.current_title = ""
                self.status.current_author = ""
            return
        except DivarLoginRequired:
            if generation != self.generation:
                return
            await asyncio.to_thread(self.save_sync_mark, False, self.status.completed, self.status.total, self.status.list_ready)
            self.status.needs_login = True
            self.status.phase = "failed"
            self.status.paused = False
            self.status.running = False
            self.status.message = "ورود به دیوار لازم است."
        except AppError as exc:
            if generation != self.generation:
                return
            await asyncio.to_thread(self.save_sync_mark, False, self.status.completed, self.status.total, self.status.list_ready)
            self.status.phase = "failed"
            self.status.paused = False
            self.status.running = False
            self.status.message = exc.message
        except Exception:
            if generation != self.generation:
                return
            await asyncio.to_thread(self.save_sync_mark, False, self.status.completed, self.status.total, self.status.list_ready)
            logger.exception("divar sync failed")
            self.status.phase = "failed"
            self.status.paused = False
            self.status.running = False
            self.status.message = "بروزرسانی دیوار ناتمام ماند."

    def _sync_colleagues(self) -> None:
        db = SessionLocal(info={"office_id": self.office_id})
        try:
            _, _, _, _, diff = refresh_colleagues(db)
            self.report["colleagues_added"] = list(diff.added)
            self.report["colleagues_removed"] = list(diff.removed)
            self.report["colleague_phones"] = list(diff.phones)
            self.report["colleague_renames"] = list(diff.renames)
        finally:
            db.close()

    def _session_flags(self) -> tuple[list, str, bool]:
        db = SessionLocal(info={"office_id": self.office_id})
        try:
            row = db.get(DivarConnection, self.office_id)
            if row is None or not row.cookies:
                raise DivarLoginRequired
            return list(row.cookies or []), row.front_token or "", bool(row.posts_url)
        finally:
            db.close()

    def _colleague_pairs(self) -> list[tuple[str, str]]:
        db = SessionLocal(info={"office_id": self.office_id})
        try:
            row = db.get(DivarConnection, self.office_id)
            token = row.business_token if row else ""
            rows = colleague_rows(db, token)
            return [(item.name, item.phone) for item in rows]
        finally:
            db.close()

    async def _import_resolved(self, post, people: list[tuple[str, str]], url: str, token: str) -> str:
        db = SessionLocal(info={"office_id": self.office_id})
        try:
            existing = db.query(Listing).filter_by(office_id=self.office_id, source="divar", divar_token=token).one_or_none()
            if existing:
                old_name = existing.consultant_name
                consultant_changed = apply_consultant_change(existing, post.author, people)
                if consultant_changed:
                    db.commit()
                    self.report["consultant_changes"].append(
                        {
                            "title": post.title or existing.title,
                            "old_name": old_name,
                            "new_name": existing.consultant_name,
                        }
                    )
                changes = await refresh_listing_content(db, existing)
                if changes:
                    self.report["spec_changes"].append(
                        {
                            "title": existing.title,
                            "consultant": existing.consultant_name,
                            "changes": changes,
                        }
                    )
                    return "sent"
                if not consultant_changed:
                    self.report["unchanged"] += 1
                return "skipped"
            name, phone = match_colleague(post.author, people)
            agent = import_agent(db)
            listing, _warnings = await register_listing(db, agent, url, consultant_name=name, consultant_phone=phone)
            self.report["ads_added"].append({"title": listing.title, "consultant": listing.consultant_name})
            return "sent"
        except AppError as exc:
            if exc.status_code == 409:
                self.report["unchanged"] += 1
                return "skipped"
            raise
        finally:
            db.close()

    def retain_active_listings(self, tokens: set[str]) -> list[dict]:
        db = SessionLocal(info={"office_id": self.office_id})
        try:
            removed = drop_listings_outside(db, tokens)
            db.commit()
            return removed
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _remember_error(self, title: str, detail: str, *, report: bool = True) -> None:
        if len(self.status.errors) < 30:
            self.status.errors.append(f"{title}: {detail}")
        if report:
            self.report["errors"].append({"title": title, "reason": detail})


_office_jobs: dict[int, OfficeSync] = {}


def office_sync(owner: int) -> OfficeSync:
    if owner not in _office_jobs:
        _office_jobs[owner] = OfficeSync(owner)
    return _office_jobs[owner]
