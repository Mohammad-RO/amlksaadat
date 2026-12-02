import hmac

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Agent, Office
from app.security import decode_token, local_secret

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
    subject = payload.get("sub", "")
    if subject == "admin":  # Sessions issued before offices were introduced.
        subject = "1"
    if not subject.isascii() or not subject.isdecimal():
        raise HTTPException(status_code=401, detail="نشست معتبر نیست.")
    office = db.get(Office, int(subject))
    if office is None:
        raise HTTPException(status_code=401, detail="دفتر پیدا نشد.")
    db.info["office_id"] = office.id
    return office


def require_superadmin(payload: dict = Depends(get_current_payload)) -> None:
    if payload.get("role") != "superadmin" or payload.get("sub") != "superadmin":
        raise HTTPException(status_code=403, detail="دسترسی سوپرادمین لازم است.")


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


def _same(left: str, right: str) -> bool:
    left_bytes = left.encode()
    right_bytes = right.encode()
    if len(left_bytes) != len(right_bytes):
        return False
    return hmac.compare_digest(left_bytes, right_bytes)


def superadmin_password_matches(username: str, password: str) -> bool:
    if not _same(username, settings.superadmin_username):
        return False
    return _same(password, settings.superadmin_password or local_secret("superadmin-password"))
