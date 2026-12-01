from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_payload, require_admin, require_agent, require_superadmin, superadmin_password_matches
from app.models import Agent, Office
from app.schemas import AdminLogin, AgentLogin, TokenOut
from app.security import create_token, password_matches
from app.utils import normalize_phone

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


@router.post("/agent", response_model=TokenOut)
def login_agent(body: AgentLogin, db: Session = Depends(get_db)) -> TokenOut:
    try:
        phone = normalize_phone(body.phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    agent = db.query(Agent).filter(Agent.phone == phone).one_or_none()
    if agent is None or not agent.is_active:
        raise HTTPException(status_code=403, detail="این شماره مجاز نیست یا غیرفعال شده است.")
    return TokenOut(token=create_token(str(agent.id), "agent", agent.name), role="agent", name=agent.name)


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
