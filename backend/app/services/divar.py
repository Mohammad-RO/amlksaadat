import logging
import re
from dataclasses import dataclass

import httpx

from app.config import settings
from app.errors import AppError
from app.utils import parse_build_year, parse_number

logger = logging.getLogger(__name__)

MAX_LISTING_PHOTOS = 30

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8,en;q=0.7",
    "Origin": "https://divar.ir",
}


@dataclass
class DivarPost:
    title: str
    description: str
    area: float | None
    price: int | None
    bedrooms: int | None
    building_year: int | None
    image_urls: list[str]
    specs: list[tuple[str, str]]
    category: str = ""
    deal_type: str = ""
    deposit: int | None = None
    rent: int | None = None
    deposit_min: int | None = None
    deposit_max: int | None = None
    rent_min: int | None = None
    rent_max: int | None = None
    rent_convertible: bool = False


def _score_area(title: str) -> int:
    return 3 if title == "متراژ" or title.startswith("متراژ") else 0


def _score_bedrooms(title: str) -> int:
    if "خواب" in title:
        return 3
    if title in {"اتاق", "تعداد اتاق"}:
        return 2
    return 0


def _score_year(title: str) -> int:
    if "سال ساخت" in title:
        return 4
    if title in {"سن بنا", "سن ساختمان"}:
        return 3
    if "ساخت" in title:
        return 2
    return 0


def _score_price(title: str) -> int:
    if any(word in title for word in ("اجاره", "ودیعه", "رهن")):
        return 0
    if "متری" in title or "هر متر" in title:
        return 0
    if "قیمت کل" in title:
        return 4
    if title == "قیمت":
        return 3
    if "قیمت" in title:
        return 2
    return 0


def _score_deposit(title: str) -> int:
    if "تبدیل" in title:
        return 0
    if title.strip() in {"ودیعه", "رهن"}:
        return 4
    if "ودیعه" in title and "اجاره" not in title:
        return 3
    if "رهن" in title and "اجاره" not in title:
        return 2
    return 0


def _score_rent(title: str) -> int:
    if "ودیعه" in title or "تبدیل" in title:
        return 0
    if "اجاره" not in title:
        return 0
    if "ماهانه" in title:
        return 4
    return 3


def _best_value(pairs: list[tuple[str, str]], scorer) -> str | None:
    best_score = 0
    best_value = None
    for title, value in pairs:
        score = scorer(title)
        if score > best_score:
            best_score = score
            best_value = value
    return best_value


_PHOTO_ID = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
    re.IGNORECASE,
)


def _is_photo(url: str) -> bool:
    lower = url.lower()
    if any(word in lower for word in ("logo", "icon", "sprite", "avatar", "emoji", "mapimage", "/imgs/")):
        return False
    return "divarcdn" in lower or bool(re.search(r"\.(jpg|jpeg|png|webp)(?:\?|$)", lower))


def _clean_image(url: str) -> str:
    if "divarcdn" in url.lower():
        return url.split("?")[0]
    return url


def _photo_rank(url: str) -> int:
    lower = url.lower()
    if "thumbnail" in lower:
        return 0
    if "/webp_post/" in lower or "/post/" in lower:
        return 2
    return 1


def _unique_photos(urls: list[str]) -> list[str]:
    chosen: dict[str, tuple[int, str]] = {}
    order: list[str] = []
    for url in urls:
        match = _PHOTO_ID.search(url)
        key = match.group(1).lower() if match else url
        rank = _photo_rank(url)
        current = chosen.get(key)
        if current is None:
            chosen[key] = (rank, url)
            order.append(key)
            continue
        if rank > current[0]:
            chosen[key] = (rank, url)
    return [chosen[key][1] for key in order]


SPEC_WIDGETS = {
    "GROUP_INFO_ROW",
    "UNEXPANDABLE_ROW",
    "EXPANDABLE_ROW",
    "FEATURE_ROW",
    "GROUP_FEATURE_ROW",
    "INFO_ROW",
    "SELECTOR_ROW",
}
SKIP_SPEC_TITLES = {"توضیحات", "تماس", "چت", "بازگشت", "اشتراک‌گذاری", "اشتراک گذاری"}


def _spec_value(node: dict) -> str:
    value = node.get("value")
    if isinstance(value, str) and value.strip():
        return value.strip()
    available = node.get("available")
    if isinstance(available, bool):
        return "دارد" if available else "ندارد"
    return ""


def _collect(payload: object) -> tuple[list[tuple[str, str]], list[str], list[str], list[str]]:
    pairs: list[tuple[str, str]] = []
    texts: list[str] = []
    images: list[str] = []
    titles: list[str] = []

    def visit(node: object, in_spec: bool = False) -> None:
        if isinstance(node, dict):
            widget = node.get("widget_type")
            if isinstance(widget, str) and "DESCRIPTION" in widget:
                raw = node.get("data", {}).get("text") if isinstance(node.get("data"), dict) else None
                if not isinstance(raw, str):
                    raw = node.get("text")
                if isinstance(raw, str) and raw.strip():
                    texts.append(raw.strip())
            spec_here = in_spec or widget in SPEC_WIDGETS
            title = node.get("title")
            if isinstance(title, str) and widget in {"TITLE_ROW", "LEGEND_TITLE_ROW"}:
                titles.append(title.strip())
            if spec_here and isinstance(title, str):
                value = _spec_value(node)
                title = title.strip()
                if title and value and title not in SKIP_SPEC_TITLES and len(value) <= 80:
                    pairs.append((title, value))
            for key in ("url", "src", "image_url", "thumbnail_url"):
                raw = node.get(key)
                if isinstance(raw, str) and raw.startswith("http") and _is_photo(raw):
                    images.append(_clean_image(raw))
            image = node.get("image")
            if isinstance(image, str) and image.startswith("http") and _is_photo(image):
                images.append(_clean_image(image))
            for child in node.values():
                visit(child, spec_here)
        elif isinstance(node, list):
            for child in node:
                visit(child, in_spec)
        elif isinstance(node, str) and node.startswith("http") and _is_photo(node):
            images.append(_clean_image(node))

    visit(payload)
    if isinstance(payload, dict):
        seo = payload.get("seo")
        if isinstance(seo, dict) and isinstance(seo.get("title"), str):
            titles.insert(0, seo["title"].strip())
    return pairs, texts, images, titles


def category_from_payload(payload: dict) -> str:
    category, _ = taxonomy_from_payload(payload)
    return category


_LISTING_TAXONOMY = {
    "residential-sell": ("residential", "sell"),
    "apartment-sell": ("residential", "sell"),
    "house-villa-sell": ("residential", "sell"),
    "plot-old": ("residential", "sell"),
    "residential-rent": ("residential", "rent"),
    "apartment-rent": ("residential", "rent"),
    "house-villa-rent": ("residential", "rent"),
    "commercial-sell": ("commercial", "sell"),
    "office-sell": ("commercial", "sell"),
    "shop-sell": ("commercial", "sell"),
    "industry-agriculture-business-sell": ("commercial", "sell"),
    "commercial-rent": ("commercial", "rent"),
    "office-rent": ("commercial", "rent"),
    "shop-rent": ("commercial", "rent"),
    "industry-agriculture-business-rent": ("commercial", "rent"),
}


def taxonomy_from_payload(payload: dict) -> tuple[str, str]:
    slugs = [payload.get("category")]
    webengage = payload.get("webengage")
    if isinstance(webengage, dict):
        slugs.append(webengage.get("cat_2"))
    analytics = payload.get("analytics")
    if isinstance(analytics, dict):
        slugs.append(analytics.get("cat2"))
    for slug in slugs:
        if not isinstance(slug, str):
            continue
        taxonomy = _LISTING_TAXONOMY.get(slug.strip().lower().replace("_", "-"))
        if taxonomy is not None:
            return taxonomy
    return "", ""


def _money_value(raw: str | None) -> int | None:
    if not raw or not raw.strip():
        return None
    if any(word in raw for word in ("توافق", "رایگان")):
        return None
    number = parse_number(raw)
    if number is None:
        return None
    return int(number)


def _money_sides(node: object) -> list[int]:
    if not isinstance(node, dict):
        return []
    values: list[int] = []
    for key in ("value", "transformed_value"):
        raw = node.get(key)
        if raw is None or raw == "":
            continue
        amount = _money_value(str(raw))
        if amount is None and str(raw).strip() in {"0", "۰"}:
            amount = 0
        if amount is not None:
            values.append(amount)
    return values


def _bounds_from_values(values: list[int], *, fill_zero: bool) -> tuple[int | None, int | None]:
    amounts = list(values)
    if fill_zero and len(amounts) == 1:
        amounts.append(0)
    if not amounts:
        return None, None
    return min(amounts), max(amounts)


def _rent_slider_data(payload: dict) -> dict | None:
    found: list[dict] = []

    def visit(node: object) -> None:
        if isinstance(node, dict):
            widget = str(node.get("widget_type") or "")
            type_name = str(node.get("@type") or "")
            if widget == "RENT_SLIDER" or "RentSliderData" in type_name:
                data = node.get("data") if isinstance(node.get("data"), dict) else node
                if isinstance(data, dict) and ("credit" in data or "rent" in data):
                    found.append(data)
            for child in node.values():
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(payload)
    return found[0] if found else None


def _webengage_money(payload: dict, key: str) -> int | None:
    webengage = payload.get("webengage")
    if not isinstance(webengage, dict):
        return None
    raw = webengage.get(key)
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return _money_value(str(raw))


def parse_divar_post(payload: dict) -> DivarPost:
    pairs, texts, images, titles = _collect(payload)
    area_raw = _best_value(pairs, _score_area)
    price_raw = _best_value(pairs, _score_price)
    deposit_raw = _best_value(pairs, _score_deposit)
    rent_raw = _best_value(pairs, _score_rent)
    bedrooms_raw = _best_value(pairs, _score_bedrooms)
    year_raw = _best_value(pairs, _score_year)
    category, deal_type = taxonomy_from_payload(payload)

    area = parse_number(area_raw) if area_raw else None
    price_number = _money_value(price_raw)
    deposit_number = _money_value(deposit_raw)
    if rent_raw and any(word in rent_raw for word in ("بدون", "صفر")):
        rent_number = 0
    else:
        rent_number = _money_value(rent_raw)
        if rent_number is None and rent_raw and parse_number(rent_raw) == 0:
            rent_number = 0

    deposit_min = deposit_max = deposit_number
    rent_min = rent_max = rent_number
    rent_convertible = False
    slider = _rent_slider_data(payload)
    if deal_type == "rent" and slider is not None:
        rent_convertible = True
        credit_low, credit_high = _bounds_from_values(_money_sides(slider.get("credit")), fill_zero=False)
        rent_low, rent_high = _bounds_from_values(_money_sides(slider.get("rent")), fill_zero=True)
        if credit_low is not None:
            deposit_min, deposit_max = credit_low, credit_high
            deposit_number = credit_low
        if rent_low is not None:
            rent_min, rent_max = rent_low, rent_high
            rent_number = rent_low

    if deal_type == "rent":
        if deposit_min is None:
            credit = _webengage_money(payload, "credit")
            if credit is not None:
                deposit_number = deposit_min = deposit_max = credit
        if rent_min is None:
            rent_fallback = _webengage_money(payload, "rent")
            if rent_fallback is not None:
                rent_number = rent_min = rent_max = rent_fallback

    if deal_type == "sell":
        deposit_number = deposit_min = deposit_max = None
        rent_number = rent_min = rent_max = None
        rent_convertible = False
    elif deal_type == "rent":
        price_number = None
    bedrooms_number = parse_number(bedrooms_raw) if bedrooms_raw else None

    unique_images = _unique_photos(images)

    description = max(texts, key=len) if texts else ""
    title = next((item for item in titles if item), "")
    seen_titles: set[str] = set()
    specs: list[tuple[str, str]] = []
    for spec_title, spec_value in pairs:
        if spec_title in seen_titles:
            continue
        seen_titles.add(spec_title)
        specs.append((spec_title, spec_value))
    return DivarPost(
        title=title[:300],
        description=description,
        area=area,
        price=price_number,
        bedrooms=int(bedrooms_number) if bedrooms_number is not None else None,
        building_year=parse_build_year(year_raw),
        image_urls=unique_images[:MAX_LISTING_PHOTOS],
        specs=specs,
        category=category,
        deal_type=deal_type,
        deposit=deposit_number,
        rent=rent_number,
        deposit_min=deposit_min,
        deposit_max=deposit_max,
        rent_min=rent_min,
        rent_max=rent_max,
        rent_convertible=rent_convertible,
    )


async def fetch_divar_post(token: str) -> DivarPost:
    url = f"https://api.divar.ir/v8/posts-v2/web/{token}"
    headers = {**BROWSER_HEADERS, "Referer": f"https://divar.ir/v/{token}"}
    proxy = settings.divar_proxy.strip() or None
    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=True, proxy=proxy) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            payload = response.json()
    except httpx.HTTPStatusError as exc:
        logger.warning("divar status %s for token %s", exc.response.status_code, token)
        raise AppError("دریافت اطلاعات این آگهی از دیوار ممکن نشد.", 502) from exc
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("divar request failed for token %s", token)
        raise AppError("ارتباط با دیوار برقرار نشد. کمی بعد دوباره تلاش کنید.", 502) from exc

    if not isinstance(payload, dict):
        raise AppError("پاسخ دیوار قابل خواندن نبود.", 502)
    return parse_divar_post(payload)
