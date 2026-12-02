import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.deps import get_current_payload, require_admin, require_agent, require_superadmin, superadmin_password_matches
from app.models import Agent, OfficeAdminAccess
from app.schemas import (
    AdminOfficeSelection,
    AdminOfficeSelectionRequest,
    OfficeChoice,
    OtpLogin,
    OtpOut,
    OtpRequest,
    SuperAdminLogin,
    TokenOut,
)
from app.security import OFFICE_SELECTION_ROLE, create_office_selection_token, create_token, decode_token
from app.services.login_otp import (
    CODE_LIFETIME,
    RESEND_DELAY,
    OtpRole,
    OtpThrottled,
    request_login_otp,
    verify_login_otp,
)
from app.utils import normalize_phone, to_english_digits

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/superadmin", response_model=TokenOut)
def login_superadmin(body: SuperAdminLogin) -> TokenOut:
    if not superadmin_password_matches(body.username.strip(), body.password):
        raise HTTPException(status_code=401, detail="نام کاربری یا رمز عبور نادرست است.")
    name = "سوپرادمین"
    return TokenOut(token=create_token("superadmin", "superadmin", name), role="superadmin", name=name)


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
    return OtpOut(challenge_id=challenge_id, expires_in=CODE_LIFETIME, resend_after=RESEND_DELAY)


def _verify_otp(role: OtpRole, body: OtpLogin, db: Session) -> tuple[str, str]:
    phone = _login_phone(body.phone)
    code = to_english_digits(body.code.strip())
    if not re.fullmatch(r"[0-9]{6}", code):
        raise HTTPException(status_code=400, detail="کد تأیید باید ۶ رقم باشد.")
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


@router.post("/agent", response_model=TokenOut)
def login_agent(body: OtpLogin, db: Session = Depends(get_db)) -> TokenOut:
    phone, agent_id = _verify_otp("agent", body, db)
    agent = db.get(Agent, int(agent_id))
    if agent is None or not agent.is_active or agent.phone != phone:
        raise HTTPException(status_code=401, detail="این شماره مجاز نیست یا غیرفعال شده است.")
    token = create_token(agent_id, "agent", agent.name, verified_phone=phone)
    return TokenOut(token=token, role="agent", name=agent.name)


def _admin_session(access: OfficeAdminAccess) -> TokenOut:
    name = access.office.name
    token = create_token(access.id, "admin", name, verified_phone=access.phone)
    return TokenOut(token=token, role="admin", name=name)


@router.post("/admin", response_model=TokenOut | AdminOfficeSelection)
def login_admin(body: OtpLogin, db: Session = Depends(get_db)) -> TokenOut | AdminOfficeSelection:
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
    return AdminOfficeSelection(
        selection_token=create_office_selection_token(phone),
        offices=[OfficeChoice.model_validate(access.office) for access in memberships],
    )


@router.post("/admin/select-office", response_model=TokenOut)
def select_admin_office(body: AdminOfficeSelectionRequest, db: Session = Depends(get_db)) -> TokenOut:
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
