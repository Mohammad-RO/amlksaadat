import asyncio
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, Update
from telegram.error import RetryAfter
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, TypeHandler, filters

from app.bot.photos import listing_photo_references, send_listing_photos
from app.database import SessionLocal, write_transaction
from app.models import BuyerSession, Listing
from app.services.archive import telegram_text_chunks
from app.services.llm import listing_details, listing_preview
from app.services.matching import match_listings
from app.services.telegram_audience import track_audience_member
from app.services.telegram_filters import ANY, NO_RENT, default_filter_options, filter_choices, get_filter_settings
from app.utils import to_english_digits

logger = logging.getLogger(__name__)

BUY = "خرید"
RENT_DEAL = "رهن و اجاره"
RESTART = "شروع دوباره"
CONTINUE = "ادامه"
BACK = "مرحله قبل"
RESIDENTIAL = "مسکونی"
COMMERCIAL = "اداری و تجاری"
DEAL_CHOICES = {BUY: "sell", RENT_DEAL: "rent"}
KIND_CHOICES = {RESIDENTIAL: "residential", COMMERCIAL: "commercial"}
AGE_CHOICES: dict[str, tuple[int, int | None] | None] = {
    "نوساز": (0, 1),
    "کمتر از 5 سال": (0, 4),
    "5 تا 10 سال": (5, 10),
    "10 تا 15 سال": (10, 15),
    "15 تا 20 سال": (15, 20),
    "20 تا 30 سال": (20, 30),
    "30 سال به بالا": (30, None),
    ANY: None,
}
BEDROOM_CHOICES = {
    "تک خواب": (1, False),
    "دو خواب": (2, False),
    "سه خواب": (3, False),
    "چهار خواب و بیشتر": (4, True),
    ANY: None,
}
DEAL_PROMPT = "نوع معامله را انتخاب کنید."
KIND_PROMPT = "نوع ملک را انتخاب کنید."
AREA_PROMPT = "بازه متراژ را انتخاب کنید."
PRICE_PROMPT = "حداکثر قیمت را انتخاب کنید."
DEPOSIT_PROMPT = "حداکثر رهن را انتخاب کنید."
RENT_PROMPT = "حداکثر اجاره را انتخاب کنید."
AGE_PROMPT = "سن بنا را انتخاب کنید."
BEDROOM_PROMPT = "تعداد خواب را انتخاب کنید."


def _rtl_row(labels: list[str]) -> list[KeyboardButton]:
    return [KeyboardButton(label) for label in reversed(labels)]


def _choice_keyboard(labels: list[str], columns: int, with_back: bool) -> ReplyKeyboardMarkup:
    rows: list[list[KeyboardButton]] = []
    row: list[str] = []
    for label in labels:
        if label in {ANY, NO_RENT}:
            if row:
                rows.append(_rtl_row(row))
                row = []
            rows.append([KeyboardButton(label)])
            continue
        row.append(label)
        if len(row) == columns:
            rows.append(_rtl_row(row))
            row = []
    if row:
        rows.append(_rtl_row(row))
    if with_back:
        rows.append(_rtl_row([BACK, RESTART]))
    else:
        rows.append([KeyboardButton(RESTART)])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


DEAL_KEYBOARD = ReplyKeyboardMarkup(
    [_rtl_row([BUY, RENT_DEAL]), [KeyboardButton(RESTART)]],
    resize_keyboard=True,
)
MENU = ReplyKeyboardMarkup(
    [
        _rtl_row([BUY, RENT_DEAL]),
        _rtl_row([RESTART, CONTINUE]),
    ],
    resize_keyboard=True,
)
RESULT_MENU = ReplyKeyboardMarkup(
    [[KeyboardButton(RESTART)]],
    resize_keyboard=True,
)
KIND_KEYBOARD = ReplyKeyboardMarkup(
    [_rtl_row([RESIDENTIAL, COMMERCIAL]), _rtl_row([BACK, RESTART])],
    resize_keyboard=True,
)
AGE_KEYBOARD = _choice_keyboard(list(AGE_CHOICES), 2, with_back=True)
BEDROOM_KEYBOARD = _choice_keyboard(list(BEDROOM_CHOICES), 2, with_back=True)


FILTER_PROMPTS = {
    "area": (AREA_PROMPT, "یکی از بازه‌های متراژ را انتخاب کنید.", 2),
    "price": (PRICE_PROMPT, "یکی از گزینه‌های حداکثر قیمت را انتخاب کنید.", 1),
    "deposit": (DEPOSIT_PROMPT, "یکی از گزینه‌های حداکثر رهن را انتخاب کنید.", 1),
    "rent": (RENT_PROMPT, "یکی از گزینه‌های حداکثر اجاره را انتخاب کنید.", 1),
}
STATIC_PROMPTS = {
    "deal": (DEAL_PROMPT, DEAL_KEYBOARD),
    "kind": (KIND_PROMPT, KIND_KEYBOARD),
    "age": (AGE_PROMPT, AGE_KEYBOARD),
    "bedrooms": (BEDROOM_PROMPT, BEDROOM_KEYBOARD),
}


def _session(office: int, user_id: int, chat_id: int) -> BuyerSession:
    with SessionLocal() as db:
        with write_transaction(db):
            row = db.query(BuyerSession).filter_by(office_id=office, telegram_user_id=user_id).with_for_update().one_or_none()
            if row is None:
                row = BuyerSession(office_id=office, telegram_user_id=user_id, chat_id=chat_id, step="idle")
                db.add(row)
            row.chat_id = chat_id
        db.refresh(row)
        db.expunge(row)
        return row


def _save(row: BuyerSession) -> None:
    db = SessionLocal()
    try:
        current = db.query(BuyerSession).filter_by(id=row.id, office_id=row.office_id).one()
        current.step = row.step
        current.filter_menu = row.filter_menu
        current.area = row.area
        current.price = row.price
        current.bedrooms = row.bedrooms
        current.bedrooms_or_more = row.bedrooms_or_more
        current.bedrooms_skipped = row.bedrooms_skipped
        current.area_min = row.area_min
        current.area_max = row.area_max
        current.area_skipped = row.area_skipped
        current.price_min = row.price_min
        current.price_max = row.price_max
        current.price_skipped = row.price_skipped
        current.age_min = row.age_min
        current.age_max = row.age_max
        current.age_skipped = row.age_skipped
        current.category = row.category
        current.deal_type = row.deal_type
        current.deposit_min = row.deposit_min
        current.deposit_max = row.deposit_max
        current.deposit_skipped = row.deposit_skipped
        current.rent_min = row.rent_min
        current.rent_max = row.rent_max
        current.rent_skipped = row.rent_skipped
        current.chat_id = row.chat_id
        db.commit()
    finally:
        db.close()


def _bounds(skipped: bool, low, high):
    if skipped or (low is None and high is None):
        return None
    return (low, high)


def _preview_listing(text: str) -> str:
    return listing_preview(text)


async def _send_listing_message(bot, chat_id: int, text: str, **options) -> None:
    while True:
        try:
            await bot.send_message(chat_id, text, **options)
            return
        except RetryAfter as exc:
            await asyncio.sleep(exc.retry_after + 1)


async def _send_details(chat_id: int, code: str, context: ContextTypes.DEFAULT_TYPE) -> None:
    office = context.bot_data["office_id"]
    db = SessionLocal()
    try:
        listing = db.query(Listing).filter_by(office_id=office, unique_code=code).one_or_none()
        if listing is None:
            await context.bot.send_message(chat_id, "آگهی با این کد پیدا نشد.")
            return
        agent = listing.agent
        consultant_name = listing.consultant_name or agent.name
        consultant_phone = listing.consultant_phone or agent.phone
        text = listing_details(listing.structured_text)
        if listing.source == "kashano":
            text = text.removesuffix(f"\nکد: {listing.unique_code}").rstrip()
            if listing.source_code:
                text = f"{text}\n\nکد: {listing.source_code}"
        text = f"{text}\n\nمشاور: {consultant_name}\nشماره تماس: {consultant_phone}"
        file_ids = list(listing.image_file_ids or [])
        urls = list(listing.image_urls or [])
    finally:
        db.close()

    for chunk in telegram_text_chunks(text):
        await _send_listing_message(context.bot, chat_id, chunk)

    photos = listing_photo_references(file_ids, urls)
    if not await send_listing_photos(context.bot, office, chat_id, photos):
        if file_ids and len(file_ids) != len(urls) and urls:
            if await send_listing_photos(context.bot, office, chat_id, [("", url) for url in urls]):
                return
        await context.bot.send_message(chat_id, "عکسی برای این آگهی موجود نیست.")


def _caption(text: str) -> str:
    preview = _preview_listing(text)
    if len(preview) <= 1024:
        return preview
    return preview[:1000].rstrip() + "…"


async def _send_match(chat_id: int, code: str, text: str, file_id: str, url: str, context: ContextTypes.DEFAULT_TYPE) -> None:
    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton("اطلاعات بیشتر و تماس", callback_data=f"more:{code}")]]
    )
    caption = _caption(text)
    if await send_listing_photos(context.bot, context.bot_data["office_id"], chat_id, [(file_id, url)],
                                 caption=caption, reply_markup=keyboard):
        return
    await _send_listing_message(context.bot, chat_id, caption, reply_markup=keyboard)


async def _show_matches(chat_id: int, row: BuyerSession, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = SessionLocal()
    try:
        found = match_listings(
            db,
            area=_bounds(row.area_skipped, row.area_min, row.area_max),
            price=_bounds(row.price_skipped, row.price_min, row.price_max) if row.deal_type == "sell" else None,
            deposit=_bounds(row.deposit_skipped, row.deposit_min, row.deposit_max) if row.deal_type == "rent" else None,
            rent=_bounds(row.rent_skipped, row.rent_min, row.rent_max) if row.deal_type == "rent" else None,
            bedrooms=None if row.bedrooms_skipped else row.bedrooms,
            bedrooms_or_more=bool(row.bedrooms_or_more),
            age=_bounds(row.age_skipped, row.age_min, row.age_max),
            category=row.category or None,
            deal_type=row.deal_type or None,
            office=context.bot_data["office_id"],
        )
        payload = []
        for item in found:
            file_ids = list(item.image_file_ids or [])
            urls = list(item.image_urls or [])
            payload.append(
                (
                    item.unique_code,
                    item.structured_text,
                    file_ids[0] if file_ids else "",
                    urls[0] if urls else "",
                )
            )
    finally:
        db.close()

    if not payload:
        await context.bot.send_message(
            chat_id,
            "ملکی در بازه‌های انتخاب‌شده پیدا نشد.\n"
            "می‌توانید با «شروع دوباره» جستجوی تازه‌ای را آغاز کنید.",
            reply_markup=RESULT_MENU,
        )
        return

    await _send_listing_message(
        context.bot,
        chat_id,
        f"{len(payload)} ملک نزدیک به درخواست شما پیدا شد.\n"
        "برای هر ملک عکس اول و مشخصات تا انباری نشان داده می‌شود.\n"
        "برای بقیه عکس‌ها، متن کامل و شماره مشاور، دکمه زیر آگهی را بزنید.",
        reply_markup=RESULT_MENU,
    )
    for code, text, file_id, url in payload:
        await _send_match(chat_id, code, text, file_id, url, context)


def _cancel_search_delivery(chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> None:
    task = context.bot_data.get("search_deliveries", {}).pop(chat_id, None)
    if task is not None:
        task.cancel()


def _start_search_delivery(update: Update, row: BuyerSession, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.application.running:
        return
    chat_id = row.chat_id
    _cancel_search_delivery(chat_id, context)
    deliveries = context.bot_data.setdefault("search_deliveries", {})
    task = context.application.create_task(_show_matches(chat_id, row, context), update=update)
    deliveries[chat_id] = task

    def remove_finished(finished: asyncio.Task) -> None:
        if deliveries.get(chat_id) is finished:
            deliveries.pop(chat_id)

    task.add_done_callback(remove_finished)


def cancel_search_deliveries(application: Application) -> None:
    for task in application.bot_data.pop("search_deliveries", {}).values():
        task.cancel()


def _reset_search(row: BuyerSession) -> None:
    row.step = "deal"
    row.filter_menu = None
    row.category = ""
    row.deal_type = ""
    row.area = None
    row.price = None
    row.bedrooms = None
    row.bedrooms_or_more = False
    row.bedrooms_skipped = False
    row.area_min = None
    row.area_max = None
    row.area_skipped = False
    row.price_min = None
    row.price_max = None
    row.price_skipped = False
    row.age_min = None
    row.age_max = None
    row.age_skipped = False
    row.deposit_min = None
    row.deposit_max = None
    row.deposit_skipped = False
    row.rent_min = None
    row.rent_max = None
    row.rent_skipped = False
    _save(row)


def _store_range(row: BuyerSession, prefix: str, value) -> None:
    if value is None:
        setattr(row, f"{prefix}_skipped", True)
        setattr(row, f"{prefix}_min", None)
        setattr(row, f"{prefix}_max", None)
        return
    low, high = value
    setattr(row, f"{prefix}_skipped", False)
    setattr(row, f"{prefix}_min", low)
    setattr(row, f"{prefix}_max", high)


async def _show_filter_menu(message, row: BuyerSession, *, invalid_choice: bool = False) -> None:
    with SessionLocal() as db:
        options = get_filter_settings(db, row.office_id).options
    choices = filter_choices(options, row.step, row.deal_type)
    row.filter_menu = {"step": row.step, "choices": choices}
    _save(row)
    prompt, retry_prompt, columns = FILTER_PROMPTS[row.step]
    keyboard = _choice_keyboard(list(choices), columns, with_back=True)
    await message.reply_text(retry_prompt if invalid_choice else prompt, reply_markup=keyboard)


async def _resume(message, row: BuyerSession) -> None:
    if row.step in FILTER_PROMPTS:
        await _show_filter_menu(message, row)
    elif row.step in STATIC_PROMPTS:
        prompt, keyboard = STATIC_PROMPTS[row.step]
        await message.reply_text(prompt, reply_markup=keyboard)
    else:
        await message.reply_text(
            "جستجویی در جریان نیست.\nبرای شروع، «شروع دوباره» را بزنید.",
            reply_markup=MENU,
        )


async def _move_to(message, row: BuyerSession, step: str) -> None:
    row.step = step
    row.filter_menu = None
    if step not in FILTER_PROMPTS:
        _save(row)
    await _resume(message, row)


async def _go_back(message, row: BuyerSession) -> None:
    previous = {
        "kind": "deal",
        "area": "kind",
        "price": "area",
        "deposit": "area",
        "rent": "deposit",
        "age": "rent" if row.deal_type == "rent" else "price",
        "bedrooms": "age",
    }.get(row.step)
    if previous:
        await _move_to(message, row, previous)
    else:
        await message.reply_text(
            "جستجویی در جریان نیست.\nبرای شروع، «شروع دوباره» را بزنید.",
            reply_markup=MENU,
        )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None or update.effective_user is None or update.message is None:
        return
    if update.effective_chat.type != "private":
        return
    _cancel_search_delivery(update.effective_chat.id, context)
    row = _session(context.bot_data["office_id"], update.effective_user.id, update.effective_chat.id)
    _reset_search(row)
    await update.message.reply_text(
        "سلام.\n"
        "نوع معامله را انتخاب کنید.\n"
        "هر زمان با «شروع دوباره» از نو شروع کنید، یا با «ادامه» به همان مرحله برگردید.\n"
        "اگر کد ۸ رقمی یک آگهی را دارید، همان را ارسال کنید.",
        reply_markup=DEAL_KEYBOARD,
    )


async def continue_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None or update.effective_user is None or update.message is None:
        return
    if update.effective_chat.type != "private":
        return
    row = _session(context.bot_data["office_id"], update.effective_user.id, update.effective_chat.id)
    await _resume(update.message, row)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or query.data is None or update.effective_chat is None or update.effective_chat.type != "private":
        return
    await query.answer()
    if not query.data.startswith("more:"):
        return
    code = query.data.split(":", 1)[1]
    await _send_details(update.effective_chat.id, code, context)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat is None or update.effective_user is None or update.message is None:
        return
    if update.effective_chat.type != "private":
        return
    text = (update.message.text or "").strip()
    normalized = to_english_digits(text)
    if normalized.isdigit() and len(normalized) == 8:
        await _send_details(update.effective_chat.id, normalized, context)
        return

    row = _session(context.bot_data["office_id"], update.effective_user.id, update.effective_chat.id)
    if text == RESTART:
        _cancel_search_delivery(row.chat_id, context)
        _reset_search(row)
        await update.message.reply_text(DEAL_PROMPT, reply_markup=DEAL_KEYBOARD)
        return
    if text in DEAL_CHOICES and row.step in {"idle", "deal"}:
        _cancel_search_delivery(row.chat_id, context)
        row.deal_type = DEAL_CHOICES[text]
        row.step = "kind"
        _save(row)
        await update.message.reply_text(KIND_PROMPT, reply_markup=KIND_KEYBOARD)
        return
    if text == CONTINUE:
        await _resume(update.message, row)
        return
    if text == BACK:
        await _go_back(update.message, row)
        return

    if row.step == "deal":
        if text not in DEAL_CHOICES:
            await update.message.reply_text("یکی از دو نوع معامله را انتخاب کنید.", reply_markup=DEAL_KEYBOARD)
            return
        row.deal_type = DEAL_CHOICES[text]
        row.step = "kind"
        _save(row)
        await update.message.reply_text(KIND_PROMPT, reply_markup=KIND_KEYBOARD)
        return

    if row.step == "kind":
        if text not in KIND_CHOICES:
            await update.message.reply_text("یکی از دو نوع ملک را انتخاب کنید.", reply_markup=KIND_KEYBOARD)
            return
        row.category = KIND_CHOICES[text]
        await _move_to(update.message, row, "area")
        return

    if row.step in FILTER_PROMPTS:
        menu = row.filter_menu
        if menu is not None and menu["step"] == row.step:
            choices = menu["choices"]
        else:
            # Conversations started before this feature used the default keyboard.
            choices = filter_choices(default_filter_options(), row.step, row.deal_type)
        if normalized not in choices:
            await _show_filter_menu(update.message, row, invalid_choice=True)
            return
        _store_range(row, row.step, choices[normalized])
        next_step = {
            "area": "deposit" if row.deal_type == "rent" else "price",
            "price": "age",
            "deposit": "rent",
            "rent": "age",
        }[row.step]
        await _move_to(update.message, row, next_step)
        return

    if row.step == "age":
        if text not in AGE_CHOICES:
            await update.message.reply_text("یکی از گزینه‌های سن بنا را انتخاب کنید.", reply_markup=AGE_KEYBOARD)
            return
        _store_range(row, "age", AGE_CHOICES[text])
        row.step = "bedrooms"
        row.bedrooms = None
        row.bedrooms_or_more = False
        row.bedrooms_skipped = False
        _save(row)
        await update.message.reply_text(BEDROOM_PROMPT, reply_markup=BEDROOM_KEYBOARD)
        return

    if row.step == "bedrooms":
        if text not in BEDROOM_CHOICES:
            await update.message.reply_text("یکی از دکمه‌های تعداد خواب را بزنید.", reply_markup=BEDROOM_KEYBOARD)
            return
        choice = BEDROOM_CHOICES[text]
        if choice is None:
            row.bedrooms = None
            row.bedrooms_or_more = False
            row.bedrooms_skipped = True
        else:
            bedrooms, or_more = choice
            row.bedrooms = bedrooms
            row.bedrooms_or_more = or_more
            row.bedrooms_skipped = False
        row.step = "idle"
        _save(row)
        _start_search_delivery(update, row, context)
        return

    await update.message.reply_text(
        "«شروع دوباره» را بزنید، یا کد ۸ رقمی آگهی را ارسال کنید.",
        reply_markup=MENU,
    )


async def _log_handler_error(_update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.warning("Telegram handler failed for office %s (%s)", context.bot_data["office_id"], type(context.error).__name__)


async def _track_private_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat, user = update.effective_chat, update.effective_user
    if chat is None or chat.type != "private" or user is None or user.is_bot:
        return
    office = context.bot_data["office_id"]
    await asyncio.to_thread(track_audience_member, office, context.bot.id, user, chat)


def register_handlers(application: Application, office_id: int) -> None:
    application.bot_data["office_id"] = office_id
    application.add_error_handler(_log_handler_error)
    application.add_handler(TypeHandler(Update, _track_private_user), group=-1)
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("continue", continue_search))
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
