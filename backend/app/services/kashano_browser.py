"""Kashano's normal web login and filing UI in an isolated headless browser."""

import asyncio
import os
import re
import sys
from collections.abc import Callable
from datetime import date, datetime, time
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.async_api import Page, Response, TimeoutError as BrowserTimeout, async_playwright
from playwright.async_api import Error as BrowserError

from app.config import DATA_DIR
from app.errors import AppError
from app.services.kashano import KASHANO_HOSTS, KASHANO_URL, KashanoEntry, KashanoListing, KashanoSnapshot, entry_from_row, parse_detail
from app.utils import TEHRAN, to_english_digits


Progress = Callable[[str, int, int, str], None]
TITLE = re.compile(r"^(?:فروش|اجاره|پیش[‌ -]?فروش|رهن و اجاره|رهن کامل|اجاره کامل)\s+(?:آپارتمان|ویلا|خانه|اداری|تجاری|مغازه|زمین|کلنگی|مستغلات)")
MAX_PAGES = 1000


def _is_site(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.hostname in KASHANO_HOSTS


def _is_list_response(response: Response) -> bool:
    return _is_site(response.url) and urlsplit(response.url).path.rstrip("/") == "/api/leads"


async def _login(page: Page, username: str, password: str) -> None:
    await page.goto(f"{KASHANO_URL}signin", wait_until="domcontentloaded", timeout=45000)
    if not _is_site(page.url):
        raise AppError("صفحه ورود کاشانو معتبر نیست.", 502)
    await page.get_by_role("combobox").first.fill(username)
    await page.get_by_role("button", name="ادامه", exact=True).click()
    await page.locator('input[type="password"]').wait_for(timeout=25000)
    if not _is_site(page.url):
        raise AppError("مسیر ورود کاشانو تغییر کرده است.", 502)
    await page.locator('input[type="password"]').fill(password)
    await page.get_by_role("button", name="ادامه", exact=True).click()
    try:
        await page.wait_for_url(re.compile(r"https://(?:www\.)?kashano\.ir/(?!signin)"), timeout=30000)
    except BrowserTimeout as exc:
        text = await page.locator("body").inner_text()
        if "کد امنیتی" in text:
            raise AppError("کاشانو برای این ورود کد امنیتی درخواست کرده است.", 401) from exc
        if "رمز عبور اشتباه" in text:
            raise AppError("نام کاربری یا رمز عبور کاشانو تأیید نشد.", 401) from exc
        raise AppError("ورود به حساب کاشانو کامل نشد.", 502) from exc


def date_filter(start: date) -> str:
    # The website's date picker encodes the beginning of a Jalali day as Tehran epoch milliseconds.
    return str(int(datetime.combine(start, time.min, tzinfo=TEHRAN).timestamp() * 1000))


def filing_url(start: date) -> str:
    return f"{KASHANO_URL}leads/?{urlencode({'dateFrom': date_filter(start), 'kashano': '1'})}"


def _matches_cursor(params: dict[str, list[str]], previous: KashanoEntry | None) -> bool:
    if previous is None:
        return params.get("first") == ["0"] and "_id" not in params
    lead = previous.row["lead"]
    return params.get("_id") == [previous.identity] and params.get("sortTime") == [str(lead["sortTime"])]


async def _read_list_response(response: Response, previous: KashanoEntry | None, start: date) -> tuple[list[KashanoEntry], int]:
    if not response.ok:
        raise AppError("دریافت فهرست کاشانو ناموفق بود.", 502)
    params = parse_qs(urlsplit(response.url).query)
    try:
        limit = int(params["count"][0])
    except (KeyError, ValueError, IndexError) as exc:
        raise AppError("صفحه‌بندی فهرست کاشانو قابل تشخیص نیست.", 502) from exc
    if (not _matches_cursor(params, previous) or not 1 <= limit <= 500 or "kashano" not in params.get("sources", [""])[0].split(",")
            or params.get("archiveLabel") != ["LABEL_ACTIVE"] or params.get("dateFrom") != [date_filter(start)]):
        raise AppError("صفحه‌بندی یا منبع فهرست کاشانو تغییر کرده است.", 502)
    payload = await response.json()
    if not isinstance(payload, list) or len(payload) > limit:
        raise AppError("پاسخ فهرست کاشانو معتبر نبود.", 502)
    entries = [entry_from_row(item) for item in payload]
    if any(item.date < start or item.date > datetime.now(TEHRAN).date() for item in entries):
        raise AppError("فیلتر تاریخ فهرست کاشانو با بازه انتخاب‌شده مطابقت ندارد.", 502)
    return entries, limit


async def _next_list_response(queue: asyncio.Queue, previous: KashanoEntry | None, start: date) -> Response:
    async def wait_for_cursor() -> Response:
        while True:
            response = await queue.get()
            params = parse_qs(urlsplit(response.url).query)
            if _matches_cursor(params, previous) and params.get("dateFrom") == [date_filter(start)]:
                return response
    try:
        return await asyncio.wait_for(wait_for_cursor(), 25)
    except asyncio.TimeoutError as exc:
        raise AppError("فهرست کامل کاشانو دریافت نشد؛ عملیات حذف انجام نمی‌شود.", 502) from exc


def _titles(page: Page):
    return page.get_by_text(TITLE)


async def _scroll_list(page: Page) -> None:
    titles = _titles(page)
    if await titles.count():
        await titles.last.scroll_into_view_if_needed()
    more = page.get_by_text(re.compile(r"^(?:نمایش|مشاهده) (?:فایل‌های|آگهی‌های)?\s*بیشتر$"))
    if await more.count() and await more.first.is_visible():
        await more.first.click()
    else:
        viewport = page.viewport_size or {"width": 760, "height": 920}
        await page.mouse.move(viewport["width"] // 2, viewport["height"] * 3 // 4)
        await page.mouse.wheel(0, 1800)
        await page.keyboard.press("End")


async def _verify_filing(page: Page, empty: bool) -> None:
    if not _is_site(page.url) or not urlsplit(page.url).path.startswith("/leads/"):
        raise AppError("دسترسی به فایلینگ کاشانو برقرار نشد.", 401)
    await page.get_by_role("button", name="تغییر جستجو").wait_for(timeout=18000)
    body = await page.locator("body").text_content() or ""
    if any(text in body for text in ("اشتراک شما به پایان", "اشتراک دفتر شما به پایان", "اشتراک فایلینگ ندارید", "دسترسی ندارید")):
        raise AppError("اشتراک فایلینگ کاشانو معتبر نیست.", 401)
    if empty:
        await page.get_by_text(re.compile(r"هیچ فایلی.*پیدا نشد")).wait_for(timeout=12000)
        # An empty filing response is authoritative only while the UI confirms an active subscription.
        service_page = await page.context.new_page()
        try:
            await service_page.goto(f"{KASHANO_URL}services", wait_until="domcontentloaded", timeout=30000)
            await service_page.get_by_text("وضعیت اشتراک فایلینگ", exact=False).first.wait_for(timeout=15000)
            service_text = to_english_digits(await service_page.locator("body").inner_text()).replace("\u200c", " ")
            service_text = " ".join(service_text.split())
            if (not _is_site(service_page.url) or not re.search(
                    r"[1-9][0-9]*\s*روز\s+از اشتراک.{0,50}باقی\s*مانده", service_text)):
                raise AppError("خالی بودن فهرست کاشانو با اشتراک فعال تأیید نشد.", 502)
        finally:
            await service_page.close()


async def _collect(page: Page, queue: asyncio.Queue, start: date, progress: Progress) -> tuple[list[KashanoEntry], int]:
    entries: list[KashanoEntry] = []
    seen: set[str] = set()
    previous = None
    for _ in range(MAX_PAGES):
        response = await _next_list_response(queue, previous, start)
        batch, limit = await _read_list_response(response, previous, start)
        if previous is None:
            await _verify_filing(page, not batch)
        for item in batch:
            if item.identity in seen:
                raise AppError("فهرست کاشانو همزمان تغییر کرده است؛ دوباره بروزرسانی کنید.", 502)
            seen.add(item.identity)
            entries.append(item)
        progress("listing", len(entries), 0, "در حال خواندن فهرست فایلینگ…")
        if len(batch) < limit:
            break
        previous = batch[-1]
        await _titles(page).nth(len(entries) - 1).wait_for(timeout=15000)
        await _scroll_list(page)
    else:
        raise AppError("فهرست کاشانو به انتهای قابل تأیید نرسید.", 502)
    return entries, sum(not item.category or not item.deal_type for item in entries)


async def _entry_detail(page: Page, index: int, entry: KashanoEntry) -> KashanoListing:
    titles = _titles(page)
    while await titles.count() <= index:
        previous = await titles.count()
        await _scroll_list(page)
        try:
            await titles.nth(previous).wait_for(timeout=15000)
        except BrowserTimeout as exc:
            raise AppError("فایل موردنظر در صفحه‌بندی کاشانو پیدا نشد.", 502) from exc
    expected_path = f"/api/leads/{entry.identity}"
    async with page.expect_response(lambda res: _is_site(res.url) and urlsplit(res.url).path.rstrip("/") == expected_path,
                                    timeout=25000) as detail_response:
        await titles.nth(index).click()
    response = await detail_response.value
    if not response.ok:
        raise AppError("جزئیات یک فایل کاشانو دریافت نشد.", 502)
    data = await response.json()
    detail_entry = entry_from_row(data)
    if (detail_entry.identity, detail_entry.category, detail_entry.deal_type, detail_entry.date) != (
            entry.identity, entry.category, entry.deal_type, entry.date):
        raise AppError("اطلاعات یک فایل هنگام بروزرسانی تغییر کرد؛ دوباره تلاش کنید.", 502)
    await page.get_by_text("کد ملک:", exact=False).first.wait_for(timeout=20000)
    if not _is_site(page.url) or not urlsplit(page.url).path.startswith("/leads/view/"):
        raise AppError("صفحه جزئیات کاشانو تغییر کرده است.", 502)
    text = await page.locator("body").inner_text()
    urls = await page.locator("img").evaluate_all(
        "elements => elements.filter(img => !img.closest('.leaflet-container'))"
        ".map(img => img.currentSrc || img.src).filter(url => url && new URL(url).hostname === 'pics.kashano.ir')"
    )
    item = parse_detail(detail_entry, text, urls)
    if str(data["lead"].get("code", "")) != item.code:
        raise AppError("کد ملک در پاسخ و صفحه کاشانو یکسان نیست.", 502)
    await page.go_back(wait_until="domcontentloaded")
    await _titles(page).first.wait_for(timeout=20000)
    return item


async def _read_snapshot(username: str, password: str, start: date, progress: Progress) -> KashanoSnapshot:
    browser_dir = DATA_DIR / "playwright"
    if browser_dir.exists():
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(browser_dir))
    try:
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.launch(headless=True)
            except BrowserError as exc:
                raise AppError("مرورگر مستقل کاشانو نصب نیست یا اجرا نشد.", 503) from exc
            try:
                context = await browser.new_context(viewport={"width": 760, "height": 920}, locale="fa-IR", timezone_id="Asia/Tehran")
                page = await context.new_page()
                page.set_default_timeout(20000)
                queue: asyncio.Queue = asyncio.Queue()

                def observe(response: Response):
                    if _is_list_response(response):
                        queue.put_nowait(response)

                page.on("response", observe)
                await _login(page, username, password)
                # This is the ordinary filing page URL generated by Kashano's own date picker.
                await page.goto(filing_url(start), wait_until="domcontentloaded")
                entries, _ = await _collect(page, queue, start, progress)
                page.remove_listener("response", observe)
                selected = [(index, item) for index, item in enumerate(entries) if item.category and item.deal_type]
                skipped_types = sorted({f'{item.row["eType"]} / {item.row["lead"]["dType"]}' for item in entries
                                        if not item.category or not item.deal_type})
                items: list[KashanoListing] = []
                for index, (position, entry) in enumerate(selected, 1):
                    progress("details", index - 1, len(selected), "در حال خواندن جزئیات آگهی‌های کاشانو…")
                    try:
                        items.append(await _entry_detail(page, position, entry))
                    except AppError as exc:
                        raise AppError(f"فایل {index} از {len(selected)}: {exc.message}", exc.status_code) from exc
                progress("details", len(items), len(items), "خواندن فایل‌های کاشانو تکمیل شد.")
                return KashanoSnapshot(items, {item.identity for item in entries}, skipped_types)
            finally:
                await browser.close()
    except BrowserTimeout as exc:
        raise AppError("پاسخ یا کنترل‌های سایت کاشانو به‌موقع در دسترس نبودند.", 502) from exc
    except BrowserError as exc:
        raise AppError("ارتباط مرورگر با کاشانو کامل نشد.", 502) from exc


def _read_in_windows_browser_loop(username: str, password: str, start: date, progress: Progress) -> KashanoSnapshot:
    # Uvicorn reload/workers on Windows may use a selector loop that cannot launch
    # Playwright's subprocess. A dedicated proactor loop supports it independently.
    loop = asyncio.ProactorEventLoop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(_read_snapshot(username, password, start, progress))
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()
        asyncio.set_event_loop(None)


async def read_snapshot(username: str, password: str, start: date, progress: Progress) -> KashanoSnapshot:
    if sys.platform == "win32" and not isinstance(asyncio.get_running_loop(), asyncio.ProactorEventLoop):
        return await asyncio.to_thread(_read_in_windows_browser_loop, username, password, start, progress)
    return await _read_snapshot(username, password, start, progress)
