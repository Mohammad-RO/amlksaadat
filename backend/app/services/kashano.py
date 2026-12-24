"""Read and normalize the property data presented by Kashano's filing interface."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit, urlunsplit

import jdatetime

from app.errors import AppError
from app.services.divar import DivarPost, MAX_LISTING_PHOTOS
from app.utils import TEHRAN, current_jalali_year, format_toman, to_english_digits


KASHANO_URL = "https://www.kashano.ir/"
KASHANO_HOSTS = {"kashano.ir", "www.kashano.ir"}
ESTATE_TYPES = {
    "APARTMENT": "residential", "VILA": "residential", "APARTMENT_VILA": "residential",
    "EDARI": "commercial", "TEJARI": "commercial", "MAGHAZE": "commercial", "MAGHAZE_TEJARI": "commercial",
}
LAND_ESTATES = {"ZAMIN", "KOLANGI", "ZAMIN_KOLANGI"}
OTHER_ESTATES = LAND_ESTATES | {"MOSTAGHELAT"}
UNIT_ESTATES = {"APARTMENT", "EDARI", "TEJARI", "MAGHAZE", "MAGHAZE_TEJARI"}
DEAL_TYPES = {
    "SALE": "sell", "SALE_OR_EXCHANGE": "sell", "ADVANCE_SALE": "sell", "MORTGAGE_RENT": "rent",
    "FULL_MORTGAGE": "rent", "FULL_RENT": "rent",
}
SPEC_LABELS = {
    "زیربنا": "زیربنا", "متراژ": "متراژ", "متراژ زمین": "متراژ زمین", "مساحت زمین": "متراژ زمین",
    "سن بنا": "سن بنا",
    "سال ساخت": "سال ساخت", "تعداد خواب": "تعداد خواب", "تعداد اتاق": "تعداد اتاق",
    "طبقه": "طبقه", "طبقات": "طبقه", "تعداد طبقات": "تعداد طبقات", "تعداد واحد در طبقه": "تعداد واحد در طبقه",
    "پارکینگ": "پارکینگ", "آسانسور": "آسانسور", "انباری": "انباری", "بالکن": "بالکن",
    "نورگیر": "نورگیر", "آشپزخانه": "آشپزخانه", "کابینت": "کابینت", "کفپوش": "کفپوش",
    "سرویس بهداشتی": "سرویس بهداشتی", "سرمایش و گرمایش": "سرمایش و گرمایش", "سند": "نوع سند",
    "نما": "نما", "آبدارخانه": "آبدارخانه", "وضعیت ملک": "وضعیت ملک", "نوع کاربری": "نوع کاربری",
    "طول بر": "طول بر", "نوع واگذاری": "نوع واگذاری", "تاریخ تحویل": "تاریخ تحویل",
}
FACILITIES = {"ASANSOR": "آسانسور", "ANBARI": "انباری", "BALKON": "بالکن"}
TITLE_PATTERN = re.compile(r"^(?:پیش[‌ -]?فروش|فروش|رهن و اجاره|رهن کامل|اجاره کامل|اجاره)\s+")
MONEY_UNITS = {"تریلیون": 10**12, "میلیارد": 10**9, "میلیون": 10**6, "هزار": 10**3, "تومان": 1}
MONEY_PART = re.compile(r"(\d+(?:\.\d+)?)\s*(تریلیون|میلیارد|میلیون|هزار|تومان)?")
CONVERSION = re.compile(r"قابل\s*تبدیل(?:\s*تا)?\s+([^\n]+?)\s*(?:رهن|ودیعه)\s*(?:[،,و+ ]+)?([^\n]+?)\s*اجاره")
AREA_TEXT = re.compile(r"([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)(?:\s*متر(?:[\s‌]*مربع)?)?")


def jalali_date(value: str) -> date:
    try:
        parts = to_english_digits(value.strip()).replace("-", "/").split("/")
        if len(parts) != 3 or len(parts[0]) != 4:
            raise ValueError
        return jdatetime.date(*(int(part) for part in parts)).togregorian()
    except (ValueError, TypeError, OverflowError) as exc:
        raise AppError("تاریخ شروع شمسی معتبر نیست.", 400) from exc


def format_start_date(value: date | None) -> str:
    return jdatetime.date.fromgregorian(date=value).strftime("%Y/%m/%d") if value else ""


def normalize_kashano_url(value: str) -> str:
    try:
        url = urlsplit(value.strip())
        port = url.port
    except ValueError as exc:
        raise AppError("لینک اصلی سایت کاشانو را وارد کنید.", 400) from exc
    if (url.scheme != "https" or url.hostname not in KASHANO_HOSTS or url.username or url.password
            or url.path not in {"", "/"} or url.query or url.fragment or port not in {None, 443}):
        raise AppError("لینک اصلی سایت کاشانو را وارد کنید.", 400)
    return KASHANO_URL


def secure_image_url(value: str) -> str | None:
    try:
        url = urlsplit(value)
        if (url.scheme not in {"http", "https"} or not url.hostname or
                (url.hostname not in KASHANO_HOSTS and not url.hostname.endswith(".kashano.ir"))
                or url.username or url.password or url.port not in {None, 80, 443}):
            return None
        # Kashano emits legacy HTTP gallery URLs; request the same asset over HTTPS.
        return urlunsplit(("https", url.hostname, url.path, url.query, ""))
    except ValueError:
        return None


def _number(value: object, *, integer: bool = True) -> int | float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = Decimal(str(value).replace(",", ""))
        if not result.is_finite() or result < 0 or result > 9_000_000_000_000_000:
            return None
        return int(result) if integer else float(result)
    except (InvalidOperation, ValueError):
        return None


def _positive_area(value: object) -> float | None:
    amount = _number(value, integer=False)
    return amount if amount is not None and amount > 0 else None


def _area_from_page(value: str) -> float | None:
    text = to_english_digits(value).strip().replace("٬", ",").replace("٫", ".")
    match = AREA_TEXT.fullmatch(text)
    return _positive_area(match[1]) if match else None


def _set_listing_area(row: dict, specs: dict[str, str]) -> float | None:
    kind = row.get("eType")
    building = _area_from_page(specs.pop("زیربنا", ""))
    generic = _area_from_page(specs.pop("متراژ", ""))
    land_text = specs.pop("متراژ زمین", None)
    land = _area_from_page(land_text or "")

    if kind in LAND_ESTATES:
        area = _positive_area(row.get("size")) or land
        if area is None and kind == "ZAMIN":
            area = generic
        area_specs = (("متراژ زمین", area), ("زیربنا", building))
    else:
        area = _positive_area(row.get("sizeSubs")) or building or generic
        # Older unit records may carry their only area in size. For properties with
        # a separate land area, size cannot safely be used as the building area.
        if area is None and kind in UNIT_ESTATES and land_text is None:
            area = _positive_area(row.get("size"))
        area_specs = (("متراژ", area), ("مساحت زمین", land))

    for label, amount in area_specs:
        if amount is not None:
            specs[label] = f"{amount:g} متر"
    return area


def money_from_text(raw: str) -> int | None:
    raw = to_english_digits(raw).replace("٬", "").replace(",", "").replace("٫", ".")
    parts = MONEY_PART.findall(raw)
    if not parts or "توافق" in raw or "قیمت روز" in raw:
        return None
    result = sum(Decimal(number) * MONEY_UNITS.get(unit, 1) for number, unit in parts)
    if not any(unit for _, unit in parts) and 0 < result < 100_000:
        return None  # shorthand amounts do not state a currency scale
    return _number(result)


@dataclass(frozen=True)
class KashanoEntry:
    identity: str
    date: date
    category: str
    deal_type: str
    row: dict


@dataclass(frozen=True)
class KashanoListing:
    identity: str
    code: str
    date: date
    post: DivarPost


@dataclass(frozen=True)
class KashanoSnapshot:
    items: list[KashanoListing]
    identities: set[str]
    skipped_types: list[str]


def entry_from_row(row: object) -> KashanoEntry:
    if not isinstance(row, dict) or not isinstance(row.get("lead"), dict):
        raise AppError("ساختار فهرست کاشانو تغییر کرده است.", 502)
    lead = row["lead"]
    identity = lead.get("_id")
    kind, deal = row.get("eType"), lead.get("dType")
    if not isinstance(identity, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,55}", identity):
        raise AppError("شناسه معتبر فایل کاشانو دریافت نشد.", 502)
    if not all(isinstance(value, str) and re.fullmatch(r"[A-Z0-9_]{1,60}", value) for value in (kind, deal)):
        raise AppError("ساختار نوع ملک یا قرارداد کاشانو معتبر نبود.", 502)
    try:
        stamp = datetime.fromisoformat(str(lead["sortTime"]).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError
        posted = stamp.astimezone(TEHRAN).date()
    except (KeyError, ValueError, TypeError) as exc:
        raise AppError("تاریخ فایل کاشانو قابل خواندن نبود.", 502) from exc
    category = ESTATE_TYPES.get(kind, "")
    if kind in OTHER_ESTATES and isinstance(row.get("fitfor"), list):
        usages = set(value for value in row["fitfor"] if isinstance(value, str))
        if usages == {"USAGE_RESIDENT"}:
            category = "residential"
        elif usages and usages <= {"USAGE_OFFICE", "USAGE_COMMERCIAL"}:
            category = "commercial"
    return KashanoEntry(identity, posted, category, DEAL_TYPES.get(deal, ""), row)


def _detail_fields(text: str) -> tuple[str, str, str, dict[str, str], list[str]]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    title = next((line for line in lines if TITLE_PATTERN.match(line)), "")
    if not title:
        raise AppError("عنوان رسمی فایل کاشانو خوانده نشد.", 502)
    start = lines.index(title)
    lines = lines[start:]
    code = ""
    specs: dict[str, str] = {}
    markers: list[str] = []
    description = ""
    for index, line in enumerate(lines):
        key, sep, value = line.partition(":")
        key = key.strip()
        next_line = lines[index + 1] if index + 1 < len(lines) else ""
        if key == "کد ملک" and sep:
            code = to_english_digits(value.strip() or next_line)
        if line == "توضیحات":
            end = next((i for i in range(index + 1, len(lines)) if lines[i] in {
                "یادداشت شخصی", "بایگانی فایل", "مشتریان ملک", "+", "−", "مسیریابی",
            } or lines[i].startswith("Leaflet")), len(lines))
            description = "\n".join(lines[index + 1:end]).strip()
            break
        if line in {"یادداشت شخصی", "بایگانی فایل", "مشتریان ملک", "+", "−"}:
            break
        if sep and key in SPEC_LABELS:
            field_value = value.strip() or next_line
            if field_value and field_value not in SPEC_LABELS and not field_value.endswith(":"):
                specs[SPEC_LABELS[key]] = field_value
        if line in {"آسانسور", "آسانسور ندارد", "انبار ندارد", "انباری اختصاصی", "بالکن", "بالکن ندارد", "پارکینگ ندارد"}:
            markers.append(line)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code):
        raise AppError("کد ملک در صفحه جزئیات کاشانو خوانده نشد.", 502)
    return title, code, description, specs, markers


def _rent_range(deposit: int | None, rent: int | None, description: str, convertible: bool):
    base = (deposit, deposit, rent, rent, convertible)
    if deposit is None or rent is None or not convertible:
        return base
    match = CONVERSION.search(description)
    if not match:
        return base
    other_deposit, other_rent = (money_from_text(value) for value in match.groups())
    if other_deposit is None or other_rent is None or (deposit - other_deposit) * (rent - other_rent) > 0:
        return base
    return min(deposit, other_deposit), max(deposit, other_deposit), min(rent, other_rent), max(rent, other_rent), True


def parse_detail(entry: KashanoEntry, text: str, image_urls: list[str]) -> KashanoListing:
    title, code, description, specs, markers = _detail_fields(text)
    row, lead = entry.row, entry.row["lead"]
    if isinstance(lead.get("dscr"), str):
        description = lead["dscr"].strip()
    price_data = lead.get("price")
    if not isinstance(price_data, dict):
        price_data = {}
    title_kind = "commercial" if re.search(r"^(?:پیش[‌ -]?فروش|فروش|رهن و اجاره|رهن کامل|اجاره کامل|اجاره)\s+(?:اداری|تجاری|مغازه)", title) else (
        "residential" if re.search(r"^(?:پیش[‌ -]?فروش|فروش|رهن و اجاره|رهن کامل|اجاره کامل|اجاره)\s+(?:آپارتمان|ویلا|خانه)", title) else ""
    )
    title_deal = "sell" if title.startswith(("فروش", "پیش")) else "rent"
    if (row.get("eType") in ESTATE_TYPES and title_kind != entry.category) or title_deal != entry.deal_type:
        raise AppError("نوع ملک یا قرارداد در فهرست و جزئیات کاشانو یکسان نیست.", 502)
    # Keep only verified numerical fields. Unknown or negotiable figures stay null.
    area = _set_listing_area(row, specs)
    rooms = _number(row.get("rooms"))
    if rooms is None:
        room_text = to_english_digits(specs.get("تعداد خواب", specs.get("تعداد اتاق", "")))
        match = re.fullmatch(r"(?:بیشتر از\s+)?(\d+)", room_text)
        if match:
            rooms = int(match.group(1)) + int(room_text.startswith("بیشتر"))
    year = _number(row.get("age"))
    if "نوساز" in specs.get("سن بنا", "") or "نوساز" in specs.get("سال ساخت", ""):
        year = current_jalali_year()
    if year is not None and not 1300 <= year <= current_jalali_year() + 1:
        year = None
    sale = entry.deal_type == "sell"
    total = _number(price_data.get("total")) if sale else None
    meter = _number(price_data.get("meter")) if sale else None
    deposit = None if sale else _number(price_data.get("rahn"))
    rent = None if sale else _number(price_data.get("rent"))
    if lead["dType"] == "FULL_MORTGAGE":
        rent = 0
    elif lead["dType"] == "FULL_RENT":
        deposit = 0
    if price_data.get("desc") in {"TODAY_PRICE", "AGREEABLE_PRICE", "IN_DOLLER", "IN_EURO", "IN_POUND"}:
        total, meter, deposit, rent = None, None, None, None
    convertible = not sale and (price_data.get("canExchange") is True or "قابل تبدیل" in description)
    dmin, dmax, rmin, rmax, convertible = _rent_range(deposit, rent, description, convertible)
    if rooms is not None:
        specs.setdefault("تعداد اتاق" if entry.category == "commercial" else "تعداد خواب", str(rooms))
    if year is not None:
        specs.pop("سن بنا", None)
        specs["سال ساخت"] = str(year)
    if total is not None and total > 0:
        specs["قیمت کل"] = format_toman(total)
    else:
        total = None
    if meter is not None and meter > 0:
        specs["قیمت هر متر"] = format_toman(meter)
    for key, label in FACILITIES.items():
        if isinstance(row.get("facilities"), list) and key in row["facilities"]:
            specs.setdefault(label, "دارد")
    for marker in markers:
        for label in ("آسانسور", "بالکن", "انباری", "انبار", "پارکینگ"):
            if marker.startswith(label):
                specs.setdefault("انباری" if label == "انبار" else label, "ندارد" if "ندارد" in marker else "دارد")
    raw_images = row.get("images")
    candidates = [image for image in raw_images if isinstance(image, str)] if isinstance(raw_images, list) else []
    candidates.extend(image_urls)
    photos = list(dict.fromkeys(url for value in candidates if (url := secure_image_url(value))))[:MAX_LISTING_PHOTOS]
    post = DivarPost(title=title, description=description, area=area, price=total, bedrooms=rooms, building_year=year,
                     image_urls=photos, specs=list(specs.items()), category=entry.category, deal_type=entry.deal_type,
                     deposit=deposit, rent=rent, deposit_min=dmin, deposit_max=dmax, rent_min=rmin, rent_max=rmax,
                     rent_convertible=convertible)
    return KashanoListing(entry.identity, code, entry.date, post)
