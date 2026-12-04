import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.deps import get_current_payload, require_admin, require_agent
from app.models import Agent, Office, OfficeAdminAccess
from app.schemas import (
    OfficeSelection,
    OfficeSelectionRequest,
    OfficeChoice,
    OtpLogin,
    OtpOut,
    OtpRequest,
    SessionOut,
    TokenOut,
)
from app.security import AGENT_OFFICE_SELECTION_ROLE, OFFICE_SELECTION_ROLE, create_office_selection_token, create_token, decode_token
from app.services.login_otp import (
    CODE_LIFETIME,
    OTP_DIGITS,
    OtpRole,
    OtpThrottled,
    request_login_otp,
    verify_login_otp,
)
from app.utils import normalize_phone, to_english_digits

router = APIRouter(prefix="/auth", tags=["auth"])


def _login_phone(raw: str) -> str:
    try:
        return normalize_phone(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _send_otp(role: OtpRole, body: OtpRequest, request: Request, db: Session) -> OtpOut:
    phone = _login_phone(body.phone)
    client_host = request.client.host if request.client else "unknown"
    try:
        challenge_id = request_login_otp(db, role, phone, client_host)
    except OtpThrottled as exc:
        raise HTTPException(
            status_code=429,
            detail=f"لطفاً {exc.retry_after} ثانیه دیگر برای ارسال کد تلاش کنید.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    if challenge_id is None:
        raise HTTPException(status_code=404, detail="این شماره برای ورود به این بخش ثبت نشده یا غیرفعال است.")
    return OtpOut(challenge_id=challenge_id, expires_in=CODE_LIFETIME, resend_after=CODE_LIFETIME)


def _verify_otp(role: OtpRole, body: OtpLogin, db: Session) -> tuple[str, str]:
    phone = _login_phone(body.phone)
    code = to_english_digits(body.code.strip())
    if not re.fullmatch(rf"[0-9]{{{OTP_DIGITS}}}", code):
        raise HTTPException(status_code=400, detail="کد تأیید باید ۵ رقم باشد.")
    subject = verify_login_otp(db, role, phone, body.challenge_id, code)
    if subject is None:
        raise HTTPException(status_code=401, detail="کد تأیید نامعتبر یا منقضی شده است.")
    return phone, subject


@router.post("/agent/send-otp", response_model=OtpOut, status_code=202)
def send_agent_otp(body: OtpRequest, request: Request, db: Session = Depends(get_db)) -> OtpOut:
    return _send_otp("agent", body, request, db)


@router.post("/admin/send-otp", response_model=OtpOut, status_code=202)
def send_admin_otp(body: OtpRequest, request: Request, db: Session = Depends(get_db)) -> OtpOut:
    return _send_otp("admin", body, request, db)


def _agent_session(agent: Agent) -> TokenOut:
    token = create_token(str(agent.id), "agent", agent.name, verified_phone=agent.phone)
    return TokenOut(token=token, role="agent", name=agent.name)


@router.post("/agent", response_model=TokenOut | OfficeSelection)
def login_agent(body: OtpLogin, db: Session = Depends(get_db)) -> TokenOut | OfficeSelection:
    phone, _ = _verify_otp("agent", body, db)
    memberships = db.execute(
        select(Agent, Office).join(Office, Agent.office_id == Office.id)
        .where(Agent.phone == phone, Agent.is_active.is_(True)).order_by(Office.id)
    ).all()
    if not memberships:
        raise HTTPException(status_code=401, detail="این شماره مجاز نیست یا غیرفعال شده است.")
    if len(memberships) == 1:
        return _agent_session(memberships[0][0])
    return OfficeSelection(
        selection_token=create_office_selection_token(phone, role="agent"),
        offices=[OfficeChoice.model_validate(office) for _, office in memberships],
    )


@router.post("/agent/select-office", response_model=TokenOut)
def select_agent_office(body: OfficeSelectionRequest, db: Session = Depends(get_db)) -> TokenOut:
    try:
        payload = decode_token(body.selection_token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="برای انتخاب دفتر دوباره کد پیامکی بگیرید.") from exc
    if payload.get("role") != AGENT_OFFICE_SELECTION_ROLE:
        raise HTTPException(status_code=401, detail="برای انتخاب دفتر دوباره کد پیامکی بگیرید.")
    agent = db.scalar(select(Agent).filter_by(office_id=body.office_id, phone=payload["sub"], is_active=True))
    if agent is None:
        raise HTTPException(status_code=403, detail="دسترسی مشاوری شما به این دفتر فعال نیست.")
    return _agent_session(agent)


def _admin_session(access: OfficeAdminAccess) -> TokenOut:
    name = access.office.name
    token = create_token(access.id, "admin", name, verified_phone=access.phone)
    return TokenOut(token=token, role="admin", name=name)


@router.post("/admin", response_model=TokenOut | OfficeSelection)
def login_admin(body: OtpLogin, db: Session = Depends(get_db)) -> TokenOut | OfficeSelection:
    phone, _ = _verify_otp("admin", body, db)
    memberships = db.scalars(
        select(OfficeAdminAccess)
        .options(joinedload(OfficeAdminAccess.office, innerjoin=True))
        .filter_by(phone=phone)
        .order_by(OfficeAdminAccess.office_id)
    ).all()
    if not memberships:
        raise HTTPException(status_code=401, detail="این شماره به هیچ دفتری دسترسی ندارد.")
    if len(memberships) == 1:
        return _admin_session(memberships[0])
    return OfficeSelection(
        selection_token=create_office_selection_token(phone),
        offices=[OfficeChoice.model_validate(access.office) for access in memberships],
    )


@router.post("/admin/select-office", response_model=TokenOut)
def select_admin_office(body: OfficeSelectionRequest, db: Session = Depends(get_db)) -> TokenOut:
    try:
        payload = decode_token(body.selection_token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="برای انتخاب دفتر دوباره کد پیامکی بگیرید.") from exc
    if payload.get("role") != OFFICE_SELECTION_ROLE:
        raise HTTPException(status_code=401, detail="برای انتخاب دفتر دوباره کد پیامکی بگیرید.")
    access = db.scalar(
        select(OfficeAdminAccess)
        .options(joinedload(OfficeAdminAccess.office, innerjoin=True))
        .filter_by(office_id=body.office_id, phone=payload["sub"])
    )
    if access is None:
        raise HTTPException(status_code=403, detail="این شماره به دفتر انتخاب‌شده دسترسی ندارد.")
    return _admin_session(access)


@router.get("/me", response_model=SessionOut)
def me(payload: dict = Depends(get_current_payload), db: Session = Depends(get_db)) -> SessionOut:
    role = payload.get("role")
    if role == "admin":
        office = require_admin(payload, db)
        return SessionOut(
            token="", role="admin", name=office.name, office_name=office.name,
            description_template_enabled=office.description_template_enabled,
        )
    agent = require_agent(payload, db)
    office = db.get(Office, agent.office_id)
    return SessionOut(token="", role="agent", name=agent.name, office_name=office.name if office else None)
