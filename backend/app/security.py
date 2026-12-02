import os
import secrets
import tempfile
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from jose import JWTError, jwt

from app.config import DATA_DIR, settings

ALGORITHM = "HS256"
TOKEN_DAYS = 14
OFFICE_SELECTION_ROLE = "admin-office-selection"
AGENT_OFFICE_SELECTION_ROLE = "agent-office-selection"


@lru_cache
def local_secret(filename: str) -> str:
    path = DATA_DIR / filename
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=DATA_DIR, delete=False) as temp:
            temp.write(secrets.token_urlsafe(32).encode("ascii"))
        try:
            os.link(temp.name, path)
        except FileExistsError:
            pass
        finally:
            Path(temp.name).unlink()
    return path.read_text(encoding="ascii").strip()


def signing_key() -> str:
    if settings.secret_key and settings.secret_key != "change-this-secret":
        return settings.secret_key
    return local_secret("session-signing-key")


def create_token(subject: str, role: str, name: str, *, verified_phone: str | None = None) -> str:
    payload = {
        "sub": subject,
        "role": role,
        "name": name,
        "exp": datetime.now(timezone.utc) + timedelta(days=TOKEN_DAYS),
    }
    if verified_phone is not None:
        payload["verified_phone"] = verified_phone
    return jwt.encode(payload, signing_key(), algorithm=ALGORITHM)


def create_office_selection_token(phone: str, *, role: str = "admin") -> str:
    payload = {
        "sub": phone,
        "role": AGENT_OFFICE_SELECTION_ROLE if role == "agent" else OFFICE_SELECTION_ROLE,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }
    return jwt.encode(payload, signing_key(), algorithm=ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, signing_key(), algorithms=[ALGORITHM])
    except JWTError as exc:
        raise ValueError("نشست معتبر نیست.") from exc
