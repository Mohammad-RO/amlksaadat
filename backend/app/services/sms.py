import json
import logging
from http.client import HTTPException, HTTPSConnection
from urllib.parse import quote, urlencode

from app.config import settings
from app.errors import AppError

logger = logging.getLogger(__name__)


def check_login_sms_configured() -> None:
    if not settings.kavenegar_api_key.get_secret_value().strip() or not settings.kavenegar_template.strip():
        raise AppError("سرویس پیامک ورود هنوز تنظیم نشده است.", status_code=503)


def send_login_code(phone: str, code: str) -> None:
    api_key = settings.kavenegar_api_key.get_secret_value().strip()
    template = settings.kavenegar_template.strip()
    # The provider puts the API key in the path. Keep the path and response body out of logs.
    connection = HTTPSConnection("api.kavenegar.com", timeout=10)
    path = f"/v1/{quote(api_key, safe='')}/verify/lookup.json"
    payload = urlencode({"receptor": phone, "token": code, "template": template})
    try:
        connection.request("POST", path, payload, {"Content-Type": "application/x-www-form-urlencoded"})
        with connection.getresponse() as response:
            if response.status != 200:
                logger.warning("Kavenegar OTP request returned HTTP %d", response.status)
                raise AppError("ارسال پیامک انجام نشد. لطفاً دوباره تلاش کنید.", status_code=502)
            provider_status = json.loads(response.read(65536))["return"]["status"]
        if provider_status != 200:
            status = provider_status if isinstance(provider_status, int) else "unknown"
            logger.warning("Kavenegar rejected an OTP request (status %s)", status)
            raise AppError("ارسال پیامک انجام نشد. لطفاً دوباره تلاش کنید.", status_code=502)
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
        logger.warning("Kavenegar OTP request failed (%s)", type(exc).__name__)
        raise AppError("ارسال پیامک انجام نشد. لطفاً دوباره تلاش کنید.", status_code=502) from None
    finally:
        connection.close()
