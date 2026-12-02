import hashlib
import hmac
import json
import secrets
from time import time
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db, write_transaction
from app.models import SuperadminLoginState, SuperadminSession
from app.security import local_secret, signing_key

SESSION_DURATION = 30 * 60
LOGIN_WINDOW = 60
MAX_FAILURES = 5


def require_management_origin(request: Request) -> None:
    origin = settings.superadmin_origin
    if request.headers.get("host", "").lower() != urlsplit(origin).netloc:
        raise HTTPException(404, "این آدرس برای پنل مدیریت تعریف نشده است.")
    sent_origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD"} or sent_origin is not None:
        if sent_origin != origin:
            raise HTTPException(403, "درخواست باید از صفحهٔ مدیریت سامانه ارسال شود.")


def session_cookie_name() -> str:
    return "__Host-superadmin_session" if settings.superadmin_origin.startswith("https://") else "superadmin_session"


def session_cookie_path() -> str:
    # Keep the loopback HTTP cookie scoped to the management API during development.
    return "/" if settings.superadmin_origin.startswith("https://") else "/api/superadmin"


def _configured_credentials() -> tuple[str, str]:
    password = settings.superadmin_password or local_secret("superadmin-password")
    return settings.superadmin_username, password


def _credentials_digest(username: str, password: str) -> str:
    value = json.dumps([username, password]).encode()
    return hmac.digest(signing_key().encode(), b"superadmin-credentials:" + value, "sha256").hex()


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _login_state(db: Session) -> SuperadminLoginState:
    state = db.get(SuperadminLoginState, 1, with_for_update=True)
    if state is not None:
        return state
    try:
        with db.begin_nested():
            state = SuperadminLoginState(id=1)
            db.add(state)
            db.flush()
    except IntegrityError:
        state = db.get(SuperadminLoginState, 1, with_for_update=True)
        if state is None:
            raise
    return state


def open_superadmin_session(db: Session, password: str, old_token: str | None) -> str:
    username, expected_password = _configured_credentials()
    password_ok = hmac.compare_digest(password.encode(), expected_password.encode())
    with write_transaction(db):
        state = _login_state(db)
        now = int(time())
        if state.resets_at <= now:
            state.failures = 0
            state.resets_at = now + LOGIN_WINDOW
        if state.failures >= MAX_FAILURES:
            raise HTTPException(
                429, f"لطفاً {state.resets_at - now} ثانیه دیگر تلاش کنید.",
                headers={"Retry-After": str(state.resets_at - now)},
            )

        if password_ok:
            state.failures = 0
            token = secrets.token_urlsafe(32)
            db.execute(delete(SuperadminSession).where(SuperadminSession.expires_at <= now))
            if old_token:
                db.execute(delete(SuperadminSession).filter_by(token_digest=_token_digest(old_token)))
            db.add(SuperadminSession(
                token_digest=_token_digest(token),
                username=username,
                credentials_digest=_credentials_digest(username, expected_password),
                expires_at=now + SESSION_DURATION,
            ))
            return token
        state.failures += 1
    raise HTTPException(401, "رمز عبور سوپرادمین درست نیست.")


def require_superadmin(request: Request, db: Session = Depends(get_db)) -> str:
    token = request.cookies.get(session_cookie_name())
    if token:
        username, password = _configured_credentials()
        with db.begin():
            actor = db.scalar(
                select(SuperadminSession.username).filter_by(
                    token_digest=_token_digest(token),
                    username=username,
                    credentials_digest=_credentials_digest(username, password),
                ).where(SuperadminSession.expires_at > int(time()))
            )
        if actor is not None:
            return actor
    raise HTTPException(401, "برای ادامه وارد پنل مدیریت سامانه شوید.")


def close_superadmin_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(SuperadminSession).filter_by(token_digest=_token_digest(token)))
        db.commit()
