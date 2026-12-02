import hmac
import secrets
from time import time
from typing import Literal

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import write_transaction
from app.models import AdminLoginChallenge, Agent, AgentLoginChallenge, OfficeAdminAccess, OtpSendLimit
from app.security import signing_key
from app.services.sms import check_login_sms_configured, send_login_code

CODE_LIFETIME = 100
OTP_DIGITS = 5
MAX_ATTEMPTS = 5
OtpRole = Literal["agent", "admin"]


class OtpThrottled(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(retry_after)


def _digest(value: str) -> str:
    return hmac.digest(signing_key().encode(), value.encode(), "sha256").hex()


def _code_digest(role: OtpRole, subject: str, phone: str, challenge_id: str, code: str) -> str:
    return _digest(f"{role}-otp:code:{subject}:{phone}:{challenge_id}:{code}")


def _active_subject(db: Session, role: OtpRole, phone: str) -> str | None:
    if role == "admin":
        return db.scalar(select(OfficeAdminAccess.phone).filter_by(phone=phone).limit(1))
    return db.scalar(select(Agent.phone).filter_by(phone=phone, is_active=True).limit(1))


def _challenge_model_and_key(role: OtpRole, subject: str):
    if role == "admin":
        return AdminLoginChallenge, {"phone": subject}
    return AgentLoginChallenge, {"phone": subject}


def _take_send_slot(db: Session, key: str, now: int, maximum: int | None, window: int, cooldown: int = 0) -> str:
    # Keep the existing key namespace so both login roles share the current SMS limits.
    key = _digest(f"agent-otp:limit:{key}")
    limit = db.get(OtpSendLimit, key, with_for_update=True)
    if limit is None:
        limit = OtpSendLimit(key=key, count=1, resets_at=now + window, next_allowed_at=now + cooldown)
        try:
            with db.begin_nested():
                db.add(limit)
                db.flush()
        except IntegrityError:
            # A concurrent request created this rate limit before we could insert it.
            limit = db.get(OtpSendLimit, key, with_for_update=True)
            if limit is None:
                raise
        else:
            return key

    if limit.resets_at <= now or maximum is None:
        limit.count = 0
        limit.resets_at = now + window
    retry_at = limit.next_allowed_at
    if maximum is not None and limit.count >= maximum:
        retry_at = max(retry_at, limit.resets_at)
    if retry_at > now:
        raise OtpThrottled(retry_at - now)
    limit.count += 1
    limit.next_allowed_at = now + cooldown
    return key


def request_login_otp(db: Session, role: OtpRole, phone: str, client_host: str) -> str | None:
    with write_transaction(db):
        now = int(time())
        db.execute(
            delete(OtpSendLimit).where(OtpSendLimit.resets_at <= now, OtpSendLimit.next_allowed_at <= now)
        )
        _take_send_slot(db, f"ip:{client_host}", now, maximum=30, window=900)
        subject = _active_subject(db, role, phone)
        if subject is None:
            return None

        check_login_sms_configured()
        phone_limit_key = _take_send_slot(
            db, f"phone:{phone}", now, maximum=None, window=CODE_LIFETIME, cooldown=CODE_LIFETIME,
        )
        challenge_id = secrets.token_urlsafe(24)
        model, key = _challenge_model_and_key(role, subject)
        challenge = db.get(model, key, with_for_update=True)
        if challenge is None:
            challenge = model(**key)
            db.add(challenge)
        code = f"{secrets.randbelow(10 ** OTP_DIGITS):0{OTP_DIGITS}d}"
        challenge.phone = phone
        if role == "agent":
            challenge.subject = subject
        challenge.challenge_id = challenge_id
        challenge.code_digest = _code_digest(role, subject, phone, challenge_id, code)
        challenge.expires_at = 0
        challenge.attempts_left = MAX_ATTEMPTS

    # Commit the reservation before contacting Kavenegar. A pending code cannot be used to log in.
    send_login_code(phone, code)
    with db.begin():
        expires_at = int(time()) + CODE_LIFETIME
        # Keep the send cooldown aligned with the expiry of this successfully sent code.
        db.execute(
            update(OtpSendLimit)
            .filter_by(key=phone_limit_key, next_allowed_at=now + CODE_LIFETIME)
            .values(next_allowed_at=expires_at)
        )
        db.execute(
            update(model)
            .filter_by(**key, challenge_id=challenge_id)
            .values(expires_at=expires_at)
        )
    return challenge_id


def verify_login_otp(db: Session, role: OtpRole, phone: str, challenge_id: str, code: str) -> str | None:
    with write_transaction(db):
        subject = _active_subject(db, role, phone)
        if subject is None:
            return None

        model, key = _challenge_model_and_key(role, subject)
        challenge = db.get(model, key, with_for_update=True)
        if (
            challenge is None
            or challenge.phone != phone
            or not hmac.compare_digest(challenge.challenge_id, challenge_id)
            or challenge.expires_at <= int(time())
        ):
            return None

        digest_subject = challenge.subject if role == "agent" else subject
        if hmac.compare_digest(challenge.code_digest, _code_digest(role, digest_subject, phone, challenge_id, code)):
            db.delete(challenge)
            return subject

        challenge.attempts_left -= 1
        if challenge.attempts_left == 0:
            db.delete(challenge)
        return None
