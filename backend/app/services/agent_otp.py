import hmac
import secrets
from contextlib import contextmanager
from time import time

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Agent, AgentLoginChallenge, AgentOtpLimit
from app.security import signing_key
from app.services.sms import check_login_sms_configured, send_login_code

CODE_LIFETIME = 120
RESEND_DELAY = 60
MAX_ATTEMPTS = 5


class AgentOtpThrottled(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(retry_after)


def _digest(value: str) -> str:
    return hmac.digest(signing_key().encode(), value.encode(), "sha256").hex()


def _code_digest(agent_id: int, phone: str, challenge_id: str, code: str) -> str:
    return _digest(f"agent-otp:code:{agent_id}:{phone}:{challenge_id}:{code}")


@contextmanager
def _otp_transaction(db: Session):
    with db.begin():
        # SQLite has no SELECT FOR UPDATE, so acquire its write lock before reading OTP state.
        if db.get_bind().dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        yield


def _active_agent(db: Session, phone: str) -> Agent | None:
    return db.scalar(select(Agent).filter_by(phone=phone, is_active=True).with_for_update())


def _take_send_slot(db: Session, key: str, now: int, maximum: int, window: int, cooldown: int = 0) -> None:
    key = _digest(f"agent-otp:limit:{key}")
    limit = db.get(AgentOtpLimit, key, with_for_update=True)
    if limit is None:
        limit = AgentOtpLimit(key=key, count=1, resets_at=now + window, next_allowed_at=now + cooldown)
        try:
            with db.begin_nested():
                db.add(limit)
                db.flush()
        except IntegrityError:
            # A concurrent request created this rate limit before we could insert it.
            limit = db.get(AgentOtpLimit, key, with_for_update=True)
            if limit is None:
                raise
        else:
            return

    if limit.resets_at <= now:
        limit.count = 0
        limit.resets_at = now + window
    retry_at = limit.next_allowed_at
    if limit.count >= maximum:
        retry_at = max(retry_at, limit.resets_at)
    if retry_at > now:
        raise AgentOtpThrottled(retry_at - now)
    limit.count += 1
    limit.next_allowed_at = now + cooldown


def request_agent_otp(db: Session, phone: str, client_host: str) -> str:
    check_login_sms_configured()
    challenge_id = secrets.token_urlsafe(24)
    with _otp_transaction(db):
        now = int(time())
        db.execute(
            delete(AgentOtpLimit).where(AgentOtpLimit.resets_at <= now, AgentOtpLimit.next_allowed_at <= now)
        )
        _take_send_slot(db, f"ip:{client_host}", now, maximum=30, window=900)
        _take_send_slot(db, f"phone:{phone}", now, maximum=5, window=3600, cooldown=RESEND_DELAY)
        agent = _active_agent(db, phone)
        if agent is None:
            return challenge_id

        agent_id = agent.id
        challenge = db.get(AgentLoginChallenge, agent_id)
        if challenge is None:
            challenge = AgentLoginChallenge(agent_id=agent_id)
            db.add(challenge)
        code = f"{secrets.randbelow(1_000_000):06d}"
        challenge.phone = phone
        challenge.challenge_id = challenge_id
        challenge.code_digest = _code_digest(agent_id, phone, challenge_id, code)
        challenge.expires_at = 0
        challenge.attempts_left = MAX_ATTEMPTS

    # Commit the reservation before contacting Kavenegar. A pending code cannot be used to log in.
    send_login_code(phone, code)
    with db.begin():
        db.execute(
            update(AgentLoginChallenge)
            .filter_by(agent_id=agent_id, challenge_id=challenge_id)
            .values(expires_at=int(time()) + CODE_LIFETIME)
        )
    return challenge_id


def verify_agent_otp(db: Session, phone: str, challenge_id: str, code: str) -> tuple[int, str] | None:
    with _otp_transaction(db):
        agent = _active_agent(db, phone)
        if agent is None:
            return None

        challenge = db.get(AgentLoginChallenge, agent.id)
        if (
            challenge is None
            or challenge.phone != phone
            or not hmac.compare_digest(challenge.challenge_id, challenge_id)
            or challenge.expires_at <= int(time())
        ):
            return None

        if hmac.compare_digest(challenge.code_digest, _code_digest(agent.id, phone, challenge_id, code)):
            db.delete(challenge)
            return agent.id, agent.name

        challenge.attempts_left -= 1
        if challenge.attempts_left == 0:
            db.delete(challenge)
        return None
