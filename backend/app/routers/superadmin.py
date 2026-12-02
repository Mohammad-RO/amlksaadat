from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.schemas import SuperAdminLogin, SuperadminSessionOut
from app.services.superadmin import (
    SESSION_DURATION,
    close_superadmin_session,
    open_superadmin_session,
    require_superadmin,
    session_cookie_name,
    session_cookie_path,
)

router = APIRouter(prefix="/superadmin", tags=["superadmin"])


@router.post("/login", response_model=SuperadminSessionOut)
def login(body: SuperAdminLogin, request: Request, response: Response, db: Session = Depends(get_db)):
    cookie = session_cookie_name()
    token = open_superadmin_session(db, body.password, request.cookies.get(cookie))
    response.set_cookie(
        cookie, token,
        max_age=SESSION_DURATION,
        path=session_cookie_path(),
        secure=settings.superadmin_origin.startswith("https://"),
        httponly=True,
        samesite="strict",
    )
    return SuperadminSessionOut(username=settings.superadmin_username)


@router.get("/session", response_model=SuperadminSessionOut)
def session(actor: str = Depends(require_superadmin)):
    return SuperadminSessionOut(username=actor)


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    cookie = session_cookie_name()
    close_superadmin_session(db, request.cookies.get(cookie))
    response = Response(status_code=204)
    response.delete_cookie(
        cookie,
        path=session_cookie_path(),
        secure=settings.superadmin_origin.startswith("https://"),
        httponly=True,
        samesite="strict",
    )
    return response
