from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Agent, Office, OfficeAdminAccess
from app.security import decode_token

bearer = HTTPBearer(auto_error=False)


def get_current_payload(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> dict:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="ابتدا وارد شوید.")
    try:
        return decode_token(credentials.credentials)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def require_admin(payload: dict = Depends(get_current_payload), db: Session = Depends(get_db)) -> Office:
    if payload.get("role") != "admin":
        raise HTTPException(status_code=403, detail="دسترسی ادمین لازم است.")
    phone = payload.get("verified_phone")
    if not phone:
        raise HTTPException(status_code=401, detail="با کد پیامکی وارد شوید.")
    access = db.get(OfficeAdminAccess, payload.get("sub", ""))
    if access is None or access.phone != phone or access.office is None:
        raise HTTPException(status_code=401, detail="دسترسی این شماره به دفتر فعال نیست.")
    db.info["office_id"] = access.office_id
    return access.office


def require_agent(
    payload: dict = Depends(get_current_payload),
    db: Session = Depends(get_db),
) -> Agent:
    if payload.get("role") != "agent":
        raise HTTPException(status_code=403, detail="دسترسی مشاور لازم است.")
    agent = db.get(Agent, int(payload["sub"]))
    if agent is None or not agent.is_active:
        raise HTTPException(status_code=401, detail="این شماره مجاز نیست یا غیرفعال شده است.")
    if payload.get("verified_phone") != agent.phone:
        raise HTTPException(status_code=401, detail="لطفاً دوباره با کد پیامکی وارد شوید.")
    db.info["office_id"] = agent.office_id
    return agent
