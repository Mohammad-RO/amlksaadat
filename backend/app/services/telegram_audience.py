from tempfile import SpooledTemporaryFile

from sqlalchemy import exists, false, func, literal, select, true, union_all
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session
from telegram import Chat, User
from xlsxwriter import Workbook

from app.database import SessionLocal
from app.models import BuyerSession, OfficeTelegramBot, TelegramAudienceMember, utcnow
from app.schemas import TelegramAudiencePage, TelegramAudienceUser
from app.utils import format_jalali


def track_audience_member(office: int, bot_id: int, user: User, chat: Chat) -> None:
    with SessionLocal.begin() as db:
        insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgres_insert
        member = TelegramAudienceMember
        statement = insert(member).values(
            office_id=office,
            telegram_user_id=user.id,
            bot_id=bot_id,
            chat_id=chat.id,
            full_name=user.full_name,
            username=user.username,
            last_seen_at=utcnow(),
        )
        db.execute(statement.on_conflict_do_update(
            index_elements=[member.office_id, member.telegram_user_id, member.bot_id],
            set_={
                "chat_id": statement.excluded.chat_id,
                "full_name": statement.excluded.full_name,
                "username": statement.excluded.username,
                "last_seen_at": statement.excluded.last_seen_at,
            },
            where=member.last_seen_at <= statement.excluded.last_seen_at,
        ))


def confirmed_audience(office: int, bot_id: int | None):
    return select(TelegramAudienceMember).where(
        TelegramAudienceMember.office_id == office, TelegramAudienceMember.bot_id == bot_id,
    )


def _audience(office: int, bot_id: int | None):
    member = TelegramAudienceMember
    verified = select(
        member.telegram_user_id,
        member.full_name,
        member.username,
        member.last_seen_at,
        true().label("verified_for_bot"),
    ).where(member.office_id == office, member.bot_id == bot_id)

    # Old sessions lack a bot identity. Once a user is tracked on a specific bot,
    # use that evidence instead of treating the old session as current.
    legacy = select(
        BuyerSession.telegram_user_id,
        literal(None).label("full_name"),
        literal(None).label("username"),
        BuyerSession.updated_at.label("last_seen_at"),
        false().label("verified_for_bot"),
    ).where(
        BuyerSession.office_id == office,
        ~exists().where(member.office_id == office, member.telegram_user_id == BuyerSession.telegram_user_id),
    )
    return union_all(verified, legacy).subquery()


def _ordered_audience(audience):
    return select(audience).order_by(audience.c.last_seen_at.desc().nulls_last(), audience.c.telegram_user_id.desc())


def list_audience(db: Session, office: int, page: int, page_size: int) -> TelegramAudiencePage:
    config = db.execute(select(
        OfficeTelegramBot.bot_id, OfficeTelegramBot.username, OfficeTelegramBot.enabled,
    ).filter_by(office_id=office)).one_or_none()
    audience = _audience(office, config.bot_id if config else None)
    total, reachable = db.execute(select(
        func.count(), func.count().filter(audience.c.verified_for_bot),
    ).select_from(audience)).one()
    page = min(page, max(1, (total + page_size - 1) // page_size))
    rows = db.execute(_ordered_audience(audience).offset((page - 1) * page_size).limit(page_size))
    return TelegramAudiencePage(
        total=total,
        reachable_total=reachable,
        page=page,
        page_size=page_size,
        bot_id=str(config.bot_id) if config else None,
        bot_username=config.username if config else None,
        bot_enabled=bool(config and config.enabled),
        users=[
            TelegramAudienceUser(
                telegram_user_id=str(row.telegram_user_id),
                full_name=row.full_name,
                username=row.username,
                last_seen=format_jalali(row.last_seen_at) if row.last_seen_at else None,
                verified_for_bot=row.verified_for_bot,
            )
            for row in rows
        ],
    )


def audience_workbook(db: Session, office: int):
    bot_id = db.scalar(select(OfficeTelegramBot.bot_id).filter_by(office_id=office))
    rows = db.execute(_ordered_audience(_audience(office, bot_id)).execution_options(yield_per=1000))
    output = SpooledTemporaryFile(max_size=4 * 1024 * 1024, mode="w+b")
    try:
        with Workbook(output, {"constant_memory": True}) as workbook:
            heading = workbook.add_format({"bold": True, "bg_color": "#E7F1EB"})
            columns = ("نام", "نام کاربری", "شناسه تلگرام", "آخرین تعامل", "سابقه با ربات فعلی")
            sheet = None
            for index, row in enumerate(rows):
                number = index % 1_048_575 + 1
                if number == 1:
                    sheet = _audience_sheet(workbook, columns, heading)
                values = (
                    row.full_name or "",
                    f"@{row.username}" if row.username else "",
                    str(row.telegram_user_id),
                    format_jalali(row.last_seen_at) if row.last_seen_at else "",
                    "تأیید شده" if row.verified_for_bot else "سابقهٔ قبلی",
                )
                for column, value in enumerate(values):
                    # Preserve IDs and treat Telegram names as text even if they start with "=".
                    sheet.write_string(number, column, value)
            if sheet is None:
                _audience_sheet(workbook, columns, heading)
        output.seek(0)
        return output
    except Exception:
        output.close()
        raise


def _audience_sheet(workbook, columns, heading):
    sheet = workbook.add_worksheet()
    sheet.right_to_left()
    sheet.freeze_panes(1, 0)
    sheet.set_column(0, len(columns) - 1, 24)
    sheet.write_row(0, 0, columns, heading)
    return sheet
