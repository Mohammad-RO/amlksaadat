from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.database import get_db, office_id
from app.deps import get_current_payload, require_admin
from app.schemas import (
    TelegramAudienceMessageIn, TelegramAudienceMessageOut, TelegramAudiencePage,
    TelegramBroadcastIn, TelegramBroadcastOut, TelegramIdentifier,
)
from app.services.telegram_audience import audience_workbook, list_audience
from app.services.telegram_broadcasts import latest_broadcast, queue_broadcast
from app.services.telegram_messages import send_audience_message

router = APIRouter(prefix="/admin/telegram-users", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("", response_model=TelegramAudiencePage)
def telegram_users(
    response: Response,
    db: Session = Depends(get_db),
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
) -> TelegramAudiencePage:
    response.headers["Cache-Control"] = "no-store"
    return list_audience(db, office_id(db), page, page_size=25)


@router.get("/export")
def export_telegram_users(db: Session = Depends(get_db)) -> StreamingResponse:
    workbook = audience_workbook(db, office_id(db))

    def chunks():
        with workbook:
            while chunk := workbook.read(64 * 1024):
                yield chunk

    return StreamingResponse(
        chunks(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="telegram-users.xlsx"', "Cache-Control": "no-store"},
        background=BackgroundTask(workbook.close),
    )


@router.get("/broadcasts/latest", response_model=TelegramBroadcastOut | None)
def telegram_broadcast_status(response: Response, db: Session = Depends(get_db)) -> TelegramBroadcastOut | None:
    response.headers["Cache-Control"] = "no-store"
    return latest_broadcast(db, office_id(db))


@router.post("/broadcasts", response_model=TelegramBroadcastOut, status_code=202)
def create_telegram_broadcast(
    body: TelegramBroadcastIn,
    response: Response,
    payload: dict = Depends(get_current_payload),
    db: Session = Depends(get_db),
) -> TelegramBroadcastOut:
    response.headers["Cache-Control"] = "no-store"
    return queue_broadcast(db, office_id(db), payload["sub"], body)


@router.post("/{telegram_user_id}/messages", response_model=TelegramAudienceMessageOut)
async def message_telegram_user(
    telegram_user_id: TelegramIdentifier,
    body: TelegramAudienceMessageIn,
    response: Response,
    payload: dict = Depends(get_current_payload),
    db: Session = Depends(get_db),
) -> TelegramAudienceMessageOut:
    response.headers["Cache-Control"] = "no-store"
    return await send_audience_message(db, office_id(db), payload["sub"], int(telegram_user_id), body)
