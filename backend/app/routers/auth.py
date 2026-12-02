import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_payload, require_admin, require_agent, require_superadmin, superadmin_password_matches
from app.models import Office
from app.schemas import AdminLogin, AgentLogin, AgentOtpOut, AgentOtpRequest, TokenOut
from app.security import create_token, password_matches
from app.services.agent_otp import (
    CODE_LIFETIME,
    RESEND_DELAY,
    AgentOtpThrottled,
    request_agent_otp,
    verify_agent_otp,
)
from app.utils import normalize_phone, to_english_digits

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/admin", response_model=TokenOut)
def login_admin(body: AdminLogin, db: Session = Depends(get_db)) -> TokenOut:
    username = body.username.strip()
    if superadmin_password_matches(username, body.password):
        name = "سوپرادمین"
        return TokenOut(token=create_token("superadmin", "superadmin", name), role="superadmin", name=name)
    office = db.query(Office).filter_by(username=username).one_or_none()
    if office is None or not password_matches(body.password, office.password_hash):
        raise HTTPException(status_code=401, detail="نام کاربری یا رمز عبور نادرست است.")
    return TokenOut(token=create_token(str(office.id), "admin", office.name), role="admin", name=office.name)


def _login_phone(raw: str) -> str:
    try:
        return normalize_phone(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/agent/send-otp", response_model=AgentOtpOut, status_code=202)
def send_agent_otp(body: AgentOtpRequest, request: Request, db: Session = Depends(get_db)) -> AgentOtpOut:
    phone = _login_phone(body.phone)
    client_host = request.client.host if request.client else "unknown"
    try:
        challenge_id = request_agent_otp(db, phone, client_host)
    except AgentOtpThrottled as exc:
        raise HTTPException(
            status_code=429,
            detail=f"لطفاً {exc.retry_after} ثانیه دیگر برای ارسال کد تلاش کنید.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    return AgentOtpOut(challenge_id=challenge_id, expires_in=CODE_LIFETIME, resend_after=RESEND_DELAY)


@router.post("/agent", response_model=TokenOut)
def login_agent(body: AgentLogin, db: Session = Depends(get_db)) -> TokenOut:
    phone = _login_phone(body.phone)
    code = to_english_digits(body.code.strip())
    if not re.fullmatch(r"[0-9]{6}", code):
        raise HTTPException(status_code=400, detail="کد تأیید باید ۶ رقم باشد.")
    agent = verify_agent_otp(db, phone, body.challenge_id, code)
    if agent is None:
        raise HTTPException(status_code=401, detail="کد تأیید نامعتبر یا منقضی شده است.")
    agent_id, name = agent
    return TokenOut(token=create_token(str(agent_id), "agent", name, verified_phone=phone), role="agent", name=name)


@router.get("/me", response_model=TokenOut)
def me(payload: dict = Depends(get_current_payload), db: Session = Depends(get_db)) -> TokenOut:
    role = payload.get("role")
    if role == "admin":
        return TokenOut(token="", role="admin", name=require_admin(payload, db).name)
    if role == "superadmin":
        require_superadmin(payload)
        return TokenOut(token="", role="superadmin", name="سوپرادمین")
    agent = require_agent(payload, db)
    return TokenOut(token="", role="agent", name=agent.name)
