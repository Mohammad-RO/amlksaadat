import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import URL, create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base, get_db
from app.errors import AppError
from app.main import handle_app_error
from app.models import Agent, AgentLoginChallenge, Office, OfficeAdminAccess, OtpSendLimit
from app.routers import admin, auth
from app.security import create_token
from app.services.login_otp import CODE_LIFETIME, MAX_ATTEMPTS, _digest
from app.services.sms import send_login_code


class AgentOtpTest(unittest.TestCase):
    phone = "09120000001"
    disabled_phone = "09120000002"
    send_url = "/api/auth/agent/send-otp"
    login_url = "/api/auth/agent"

    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        directory = resources.enter_context(TemporaryDirectory())
        engine = create_engine(URL.create("sqlite", database=str(Path(directory) / "otp.db")))
        resources.callback(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine)
        with self.sessions.begin() as db:
            db.add(Office(id=1, name="Test office", admin_access=[
                OfficeAdminAccess(id="test-admin-access", phone="09120000004"),
            ]))
            db.add_all([
                Agent(id=1, name="Active agent", phone=self.phone, office_id=1),
                Agent(id=2, name="Disabled agent", phone=self.disabled_phone, office_id=1, is_active=False),
            ])

        def db_override():
            with self.sessions() as db:
                yield db

        app = FastAPI()
        app.add_exception_handler(AppError, handle_app_error)
        app.include_router(auth.router, prefix="/api")
        app.include_router(admin.router, prefix="/api")
        app.dependency_overrides[get_db] = db_override
        self.client = resources.enter_context(TestClient(app))
        resources.enter_context(patch.object(settings, "secret_key", "test-signing-key"))
        resources.enter_context(patch.object(settings, "kavenegar_api_key", SecretStr("fake-key")))
        resources.enter_context(patch.object(settings, "kavenegar_template", "agent-login"))
        self.send_sms = resources.enter_context(patch("app.services.login_otp.send_login_code"))
        self.clock = 1_800_000_000
        resources.enter_context(patch("app.services.login_otp.time", side_effect=lambda: self.clock))

    def send(self, phone=None):
        return self.client.post(self.send_url, json={"phone": phone or self.phone})

    def challenge(self):
        result = self.send()
        self.assertEqual(result.status_code, 202)
        return result.json()["challenge_id"], self.send_sms.call_args.args[1]

    def login(self, challenge_id, code, phone=None):
        return self.client.post(self.login_url, json={
            "phone": phone or self.phone, "challenge_id": challenge_id, "code": code,
        })

    def test_phone_only_and_old_tokens_cannot_grant_a_session(self):
        self.assertEqual(self.client.post(self.login_url, json={"phone": self.phone}).status_code, 422)
        legacy = create_token("1", "agent", "Active agent")
        response = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {legacy}"})
        self.assertEqual(response.status_code, 401)

    def test_only_active_number_receives_code_and_otp_can_be_used_once(self):
        with self.sessions.begin() as db:
            db.add(Office(id=2, name="Second office"))
            db.get(Agent, 1).office_id = 2
        disabled = self.send(self.disabled_phone)
        unknown = self.send("09120000003")
        self.assertEqual([disabled.status_code, unknown.status_code], [404, 404])
        self.assertEqual(disabled.json(), unknown.json())
        self.assertNotIn("challenge_id", unknown.json())
        self.send_sms.assert_not_called()
        with patch("app.services.login_otp.secrets.randbelow", return_value=1234):
            challenge = self.send("+۹۸ ۹۱۲ ۰۰۰ ۰۰۰۱")
        self.assertEqual(challenge.status_code, 202)
        phone, code = self.send_sms.call_args.args
        self.assertEqual(phone, self.phone)
        self.assertEqual(code, "01234")
        challenge_id = challenge.json()["challenge_id"]
        self.assertNotIn("code", challenge.json())
        with self.sessions() as db:
            self.assertNotEqual(db.get(AgentLoginChallenge, self.phone).code_digest, code)
        self.assertEqual(self.login(challenge_id, code + "0").status_code, 400)
        self.clock += 99
        response = self.login(challenge_id, code.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["role"], "agent")
        token = response.json()["token"]
        session = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(session.status_code, 200)
        self.assertEqual(session.json()["name"], "Active agent")
        self.assertEqual(session.json()["office_name"], "Second office")
        self.assertEqual(self.login(challenge_id, code).status_code, 401)

    def test_resend_is_available_when_the_code_expires_after_one_hundred_seconds(self):
        def delayed_delivery(_phone, _code):
            self.clock += 8

        self.send_sms.side_effect = delayed_delivery
        response = self.send()
        self.assertEqual(response.status_code, 202)
        challenge = response.json()
        self.assertEqual((challenge["expires_in"], challenge["resend_after"]), (100, 100))
        previous = challenge["challenge_id"]
        previous_code = self.send_sms.call_args.args[1]
        self.send_sms.side_effect = None

        self.clock += 99
        limited = self.send("+989120000001")
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.headers["Retry-After"], "1")
        self.clock += 1
        self.assertEqual(self.login(previous, previous_code).status_code, 401)
        challenge, code = self.challenge()
        self.assertNotEqual(previous, challenge)
        self.assertEqual(self.login(previous, previous_code).status_code, 401)
        self.clock += CODE_LIFETIME
        self.assertEqual(self.login(challenge, code).status_code, 401)

    def test_limits_wrong_attempts_and_allows_resend_beyond_five_messages(self):
        challenge, code = self.challenge()
        wrong_code = "11111" if code == "00000" else "00000"
        for _ in range(MAX_ATTEMPTS):
            self.assertEqual(self.login(challenge, wrong_code).status_code, 401)
        self.assertEqual(self.login(challenge, code).status_code, 401)
        for _ in range(5):
            self.clock += CODE_LIFETIME
            self.challenge()
        self.assertEqual(self.send_sms.call_count, 6)

    def test_legacy_phone_quota_uses_only_the_remaining_cooldown(self):
        with self.sessions.begin() as db:
            db.add(OtpSendLimit(
                key=_digest(f"agent-otp:limit:phone:{self.phone}"),
                count=5,
                resets_at=self.clock + 2360,
                next_allowed_at=self.clock + 1,
            ))
        limited = self.send()
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.headers["Retry-After"], "1")
        self.send_sms.assert_not_called()
        self.clock += 1
        self.challenge()
        self.send_sms.assert_called_once()

    def test_ip_limit_applies_across_phone_numbers(self):
        for index in range(30):
            self.assertEqual(self.send(f"093500000{index:02}").status_code, 404)
        self.assertEqual(self.send().status_code, 429)
        self.send_sms.assert_not_called()

    def test_provider_failure_never_activates_a_pending_code(self):
        self.send_sms.side_effect = AppError("Provider unavailable", status_code=502)
        self.assertEqual(self.send().status_code, 502)
        with self.sessions() as db:
            challenge_id = db.get(AgentLoginChallenge, self.phone).challenge_id
        self.assertEqual(self.login(challenge_id, self.send_sms.call_args.args[1]).status_code, 401)
        self.clock += CODE_LIFETIME
        self.send_sms.side_effect = None
        challenge, code = self.challenge()
        self.assertEqual(self.login(challenge, code).status_code, 200)

    def test_unknown_number_is_rejected_even_without_sms_configuration(self):
        with patch.object(settings, "kavenegar_api_key", SecretStr("")):
            results = [self.send(phone) for phone in (self.phone, self.disabled_phone)]
        self.assertEqual([result.status_code for result in results], [503, 404])
        self.send_sms.assert_not_called()

    def test_deactivating_and_reactivating_cancels_the_pending_code(self):
        challenge, code = self.challenge()
        token = create_token("test-admin-access", "admin", "Test office", verified_phone="09120000004")
        headers = {"Authorization": f"Bearer {token}"}
        for active in (False, True):
            response = self.client.patch("/api/admin/agents/1", headers=headers, json={"is_active": active})
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.login(challenge, code).status_code, 401)

    def test_concurrent_verification_issues_only_one_session(self):
        challenge, code = self.challenge()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.login, challenge, code)
            second = pool.submit(self.login, challenge, code)
            self.assertCountEqual([first.result().status_code, second.result().status_code], [200, 401])

    def test_disabling_one_membership_preserves_phone_verification_for_other_offices(self):
        with self.sessions.begin() as db:
            db.add(Office(id=2, name="Second office"))
            db.add(Agent(id=3, name="Second membership", phone=self.phone, office_id=2))
        challenge, code = self.challenge()
        token = create_token("test-admin-access", "admin", "Test office", verified_phone="09120000004")
        response = self.client.patch("/api/admin/agents/1", headers={"Authorization": f"Bearer {token}"},
                                     json={"is_active": False})
        self.assertEqual(response.status_code, 200)
        response = self.login(challenge, code)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "Second membership")
        self.send_sms.assert_called_once()

    def test_concurrent_requests_for_the_same_phone_send_only_one_sms(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.send)
            second = pool.submit(self.send)
            self.assertCountEqual([first.result().status_code, second.result().status_code], [202, 429])
        self.send_sms.assert_called_once()


class SmsTest(unittest.TestCase):
    def test_kavenegar_lookup_and_provider_error_inside_http_success(self):
        with (
            patch.object(settings, "kavenegar_api_key", SecretStr("fake-key")),
            patch.object(settings, "kavenegar_template", "agent-login"),
            patch("app.services.sms.HTTPSConnection") as connect,
        ):
            connection = connect.return_value
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"return":{"status":200}}'
            send_login_code("09120000001", "01234")
            connection.request.assert_called_once_with(
                "POST",
                "/v1/fake-key/verify/lookup.json",
                "receptor=09120000001&token=01234&template=agent-login",
                {"Content-Type": "application/x-www-form-urlencoded"},
            )
            response.read.return_value = b'{"return":{"status":424}}'
            with self.assertLogs("app.services.sms", level="WARNING") as logs:
                with self.assertRaises(AppError) as failure:
                    send_login_code("09120000001", "01234")
            self.assertEqual(failure.exception.status_code, 502)
            self.assertNotIn("fake-key", str(logs.output))
            self.assertNotIn("01234", str(logs.output))
