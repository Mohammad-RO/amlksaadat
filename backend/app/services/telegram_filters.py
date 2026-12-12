from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import OfficeTelegramFilters
from app.schemas import TelegramAreaRange, TelegramFilterOptions, TelegramFilterSettings

ANY = "مهم نیست"
NO_RENT = "بدون اجاره"
BILLION = 1_000_000_000
MILLION = 1_000_000
Bounds = tuple[int | None, int | None] | None


def default_filter_options() -> TelegramFilterOptions:
    area_edges = (70, 90, 110, 130, 160, 190, 230, 270)
    area = [TelegramAreaRange(minimum=low, maximum=high) for low, high in zip(area_edges, area_edges[1:])]
    return TelegramFilterOptions(
        buy_area=area,
        rent_area=area,
        buy_prices=[value * BILLION for value in (50, 70, 90, 110, 140, 170, 200, 250, 300)],
        deposits=[value * BILLION for value in (1, 3, 5, 7, 10, 13, 20, 25, 30, 40, 50)],
        rents=[value * MILLION for value in (20, 40, 60, 80, 100, 150, 200, 250, 300)],
    )


def get_filter_settings(db: Session, office: int) -> TelegramFilterSettings:
    record = db.get(OfficeTelegramFilters, office)
    if record is None:
        return TelegramFilterSettings(options=default_filter_options(), revision=0)
    return TelegramFilterSettings(options=record.options, revision=record.revision)


def save_filter_settings(db: Session, office: int, settings: TelegramFilterSettings) -> TelegramFilterSettings | None:
    revision = settings.revision + 1
    options = settings.options.model_dump()
    if settings.revision == 0:
        db.add(OfficeTelegramFilters(office_id=office, options=options, revision=revision))
    else:
        result = db.execute(
            update(OfficeTelegramFilters)
            .where(OfficeTelegramFilters.office_id == office, OfficeTelegramFilters.revision == settings.revision)
            .values(options=options, revision=revision)
        )
        if result.rowcount != 1:
            db.rollback()
            return None
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return None
    return TelegramFilterSettings(options=settings.options, revision=revision)


def _format_amount(amount: int, unit: int, unit_name: str) -> str:
    whole, remainder = divmod(amount, unit)
    if not remainder:
        return f"{whole} {unit_name}"
    fraction = str(remainder).zfill(len(str(unit)) - 1).rstrip("0")
    return f"{whole}.{fraction} {unit_name}"


def filter_choices(options: TelegramFilterOptions, step: str, deal_type: str) -> dict[str, Bounds]:
    if step == "area":
        ranges = options.rent_area if deal_type == "rent" else options.buy_area
        choices = {f"{span.minimum} تا {span.maximum} متر": (span.minimum, span.maximum) for span in ranges}
        last = max(span.maximum for span in ranges)
        choices[f"{last} متر به بالا"] = (last, None)
    else:
        amounts, unit, unit_name = {
            "price": (options.buy_prices, BILLION, "میلیارد"),
            "deposit": (options.deposits, BILLION, "میلیارد"),
            "rent": (options.rents, MILLION, "میلیون"),
        }[step]
        choices = {NO_RENT: (0, 0)} if step == "rent" else {}
        prefix = "تا " if step == "price" else ""
        for ceiling in amounts:
            label = _format_amount(ceiling, unit, unit_name)
            choices[f"{prefix}{label} تومان"] = (None, ceiling)
        last = amounts[-1]
        label = _format_amount(last, unit, unit_name)
        above = {
            "price": f"{label} به بالا",
            "deposit": f"بالای {label} تومان",
            "rent": f"{label} تومان به بالا",
        }[step]
        choices[above] = (last, None)
    choices[ANY] = None
    return choices
