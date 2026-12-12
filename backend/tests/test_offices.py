import unittest
from contextlib import ExitStack
from itertools import count
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base, _initialize_offices, get_db
from app.main import app as public_app
from app.management import app as management_app
from app.models import DivarConnection, Listing, SuperadminAuditEvent
from app.security import create_token
from app.services.divar_import import OfficeSync, drop_listings_outside
from app.services.login_otp import CODE_LIFETIME
from app.services.matching import match_listings
from app.services.superadmin import LOGIN_WINDOW, MAX_FAILURES, SESSION_DURATION


class OfficesTest(unittest.TestCase):
    offices_url = "/api/superadmin/offices"
    first_phone = "09120000101"
    second_phone = "09120000102"
    management_origin = "https://superadmin.example.test"

    def setUp(self):
        self.bot_ids = count(100_000_000)
        resources = ExitStack()
        self.addCleanup(resources.close)
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        resources.callback(engine.dispose)
        self.sessions = sessionmaker(bind=engine)
        Base.metadata.create_all(engine)
        with engine.begin() as conn:
            _initialize_offices(conn)
            conn.exec_driver_sql("UPDATE offices SET description_template_enabled=TRUE WHERE id=1")

        def session():
            with self.sessions() as db:
                yield db

        resources.enter_context(patch.dict(public_app.dependency_overrides, {get_db: session}))
        resources.enter_context(patch.dict(management_app.dependency_overrides, {get_db: session}))
        self.client = TestClient(public_app, base_url="https://app.example.test")
        self.management = TestClient(
            management_app, base_url=self.management_origin, headers={"Origin": self.management_origin},
        )
        resources.callback(self.client.close)
        resources.callback(self.management.close)
        resources.enter_context(patch.object(settings, "secret_key", "test-signing-key"))
        resources.enter_context(patch.object(settings, "superadmin_password", "test-root"))
        resources.enter_context(patch.object(settings, "superadmin_origin", self.management_origin))
        resources.enter_context(patch.object(settings, "kavenegar_api_key", SecretStr("fake-key")))
        resources.enter_context(patch.object(settings, "kavenegar_template", "test-login"))
        self.send_sms = resources.enter_context(patch("app.services.login_otp.send_login_code"))
        self.clock = 1_800_000_000
        resources.enter_context(patch("app.services.login_otp.time", side_effect=lambda: self.clock))
        resources.enter_context(patch("app.services.superadmin.time", side_effect=lambda: self.clock))

    def credentials(self):
        return {"password": "test-root"}

    def superadmin(self):
        response = self.management.post("/api/superadmin/login", json=self.credentials())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"username": settings.superadmin_username})
        return response

    def headers(self, token):
        return {"Authorization": f"Bearer {token}"}

    def post_office(self, body):
        bot_id = next(self.bot_ids)
        name = f"Office{bot_id}Bot"
        token = f"{bot_id}:test-token-for-office-creation"
        with patch("app.services.telegram_bots.identify_bot", new=AsyncMock(return_value=(bot_id, name, name))):
            return self.management.post(self.offices_url, json={**body, "telegram_bot_token": token})

    def update_phones(self, office_id, phones):
        return self.management.put(f"{self.offices_url}/{office_id}/admin-phones", json={
            "admin_phones": phones,
        })

    def login_proof(self, phone, role="admin"):
        response = self.client.post(f"/api/auth/{role}/send-otp", json={"phone": phone})
        self.assertEqual(response.status_code, 202)
        challenge = response.json()
        self.assertEqual((challenge["expires_in"], challenge["resend_after"]), (100, 100))
        code = self.send_sms.call_args.args[1]
        self.assertRegex(code, r"^[0-9]{5}$")
        return {"phone": phone, "challenge_id": challenge["challenge_id"], "code": code}

    def verify_admin(self, phone):
        response = self.client.post("/api/auth/admin", json=self.login_proof(phone))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def choose_office(self, selection, office_id):
        return self.client.post("/api/auth/admin/select-office", json={
            "office_id": office_id, "selection_token": selection["selection_token"],
        })

    def test_telegram_filter_settings_are_validated_and_scoped_to_the_current_office(self):
        self.superadmin()
        self.assertEqual(self.update_phones(1, [self.first_phone]).status_code, 200)
        self.assertEqual(self.post_office({"name": "Second", "admin_phones": [self.second_phone]}).status_code, 201)
        first = self.headers(self.verify_admin(self.first_phone)["token"])
        second = self.headers(self.verify_admin(self.second_phone)["token"])
        path = "/api/admin/telegram-filters"
        self.assertEqual(self.client.get(path).status_code, 401)
        agent = self.headers(create_token("1", "agent", "Test agent"))
        self.assertEqual(self.client.get(path, headers=agent).status_code, 403)

        defaults = self.client.get(path, headers=first).json()
        self.assertEqual(defaults, self.client.get(path, headers=second).json())
        self.assertEqual(defaults["revision"], 0)
        payload = {"revision": 0, "options": {
            **defaults["options"],
            "buy_area": [{"minimum": 200, "maximum": 250}, {"minimum": 70, "maximum": 90}],
            "buy_prices": [80_000_000_000, 70_000_000_000],
        }}
        saved = self.client.put(path, headers=first, json=payload)
        self.assertEqual(saved.status_code, 200)
        result = saved.json()
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["options"]["buy_area"][0], {"minimum": 70, "maximum": 90})
        self.assertEqual(result["options"]["buy_prices"], [70_000_000_000, 80_000_000_000])
        self.assertEqual(self.client.get(path, headers=second).json(), defaults)
        self.assertEqual(self.client.put(path, headers=first, json=payload).status_code, 409)

        for label, bad_value in (
            ("buy_area", [{"minimum": 90, "maximum": 70}]),
            ("rent_area", []),
            ("buy_prices", [1.5]),
            ("deposits", [1, 1]),
            ("rents", [0]),
        ):
            with self.subTest(field=label):
                invalid = {**result, "options": {**result["options"], label: bad_value}}
                self.assertEqual(self.client.put(path, headers=first, json=invalid).status_code, 422)
        self.assertEqual(self.client.get(path, headers=first).json(), result)
        self.assertEqual(self.client.put(path, headers=first, json=result).json()["revision"], 2)

    def test_management_cookie_origin_and_public_api_isolation(self):
        login = "/api/superadmin/login"
        self.assertEqual(self.client.post(login, json=self.credentials()).status_code, 404)
        self.assertEqual(self.client.post("/api/auth/superadmin", json=self.credentials()).status_code, 404)
        self.assertEqual(self.management.post(login, json=self.credentials(), headers={
            "Host": "app.example.test",
        }).status_code, 404)
        self.assertEqual(self.management.post(login, json=self.credentials(), headers={
            "Origin": "https://app.example.test",
        }).status_code, 403)
        request = self.management.build_request("POST", login, json=self.credentials())
        del request.headers["origin"]
        self.assertEqual(self.management.send(request).status_code, 403)

        response = self.superadmin()
        cookie = response.headers["Set-Cookie"]
        self.assertTrue(cookie.startswith("__Host-superadmin_session="))
        for attribute in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"):
            self.assertIn(attribute, cookie)
        self.assertNotIn("Domain=", cookie)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(self.management.get(self.offices_url).status_code, 200)
        self.assertEqual(self.management.put(f"{self.offices_url}/1/admin-phones", json={"admin_phones": []},
                                             headers={"Origin": "https://app.example.test"}).status_code, 403)
        self.assertEqual(self.update_phones(1, [self.first_phone]).status_code, 200)
        admin_headers = self.headers(self.verify_admin(self.first_phone)["token"])
        self.assertEqual(self.management.get(self.offices_url, headers={**admin_headers, "Cookie": ""}).status_code, 401)
        old_token = self.headers(create_token("superadmin", "superadmin", "Old session"))
        self.assertEqual(self.management.get(self.offices_url, headers={**old_token, "Cookie": ""}).status_code, 401)

        old_cookie = f"__Host-superadmin_session={self.management.cookies.get('__Host-superadmin_session')}"
        self.assertEqual(self.management.post("/api/superadmin/logout").status_code, 204)
        self.assertEqual(self.management.get(self.offices_url, headers={"Cookie": old_cookie}).status_code, 401)
        self.assertEqual(self.client.get("/api/auth/me", headers=admin_headers).status_code, 200)

    def test_management_accepts_password_only_and_limits_failed_attempts(self):
        login = "/api/superadmin/login"
        self.assertEqual(self.management.post(login, json={}).status_code, 422)
        for _ in range(MAX_FAILURES):
            denied = self.management.post(login, json={"password": "wrong-password"})
            self.assertEqual(denied.status_code, 401)
        denied = self.management.post(login, json=self.credentials())
        self.assertEqual(denied.status_code, 429)
        self.assertEqual(denied.headers["Retry-After"], str(LOGIN_WINDOW))
        self.clock += LOGIN_WINDOW
        self.superadmin()
        old_token = self.management.cookies.get("__Host-superadmin_session")
        self.superadmin()
        self.assertNotEqual(self.management.cookies.get("__Host-superadmin_session"), old_token)
        self.assertEqual(self.management.get("/api/superadmin/session", headers={
            "Cookie": f"__Host-superadmin_session={old_token}",
        }).status_code, 401)
        self.clock += SESSION_DURATION
        self.assertEqual(self.management.get("/api/superadmin/session").status_code, 401)

    def test_management_accepts_generated_password_when_configuration_is_empty(self):
        with (
            patch.object(settings, "superadmin_password", ""),
            patch("app.services.superadmin.local_secret", return_value="generated-test-password") as generated,
        ):
            login = self.management.post("/api/superadmin/login", json={"password": "generated-test-password"})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(self.management.get("/api/superadmin/session").status_code, 200)
            self.assertTrue(all(call.args == ("superadmin-password",) for call in generated.call_args_list))

    def test_two_offices_and_shared_bot(self):
        path = self.offices_url
        data = {"name": "Second office", "admin_phones": [self.second_phone], "description_template_enabled": True}
        self.superadmin()
        self.assertEqual(self.update_phones(1, [self.first_phone]).status_code, 200)
        first = self.headers(self.verify_admin(self.first_phone)["token"])
        self.assertEqual(self.client.post(path, json=data, headers=first).status_code, 404)
        self.assertEqual(self.post_office(data).status_code, 201)
        self.assertEqual(len(self.management.get(path).json()), 2)
        second = self.headers(self.verify_admin(self.second_phone)["token"])
        self.assertEqual(self.client.get("/api/auth/me", headers=second).json()["name"], data["name"])
        self.assertEqual(self.client.get(path, headers=second).status_code, 404)
        agent_ids = []
        for number, headers in enumerate([first, second], start=1):
            resp = self.client.post("/api/admin/agents", headers=headers, json={
                "name": f"agent {number}", "phone": f"0912000000{number}",
            })
            self.assertEqual(resp.status_code, 201)
            agent_ids.append(resp.json()["id"])
        self.assertEqual(len(self.client.get("/api/admin/agents", headers=second).json()), 1)
        self.assertEqual(self.client.patch(f"/api/admin/agents/{agent_ids[0]}", headers=second,
                                          json={"name": "changed"}).status_code, 404)
        template = "/api/admin/description-template"
        self.assertEqual(self.client.patch(template, headers=first, json={"llm_enabled": False}).status_code, 200)
        self.assertTrue(self.client.get(template, headers=second).json()["llm_enabled"])
        with self.sessions() as db:
            for owner, agent_id in enumerate(agent_ids, start=1):
                db.add(Listing(office_id=owner, agent_id=agent_id, divar_token="shared", divar_url="test",
                               unique_code=f"{owner:08d}", title=f"listing {owner}"))
            db.add(DivarConnection(id=1, posts_url="office one link"))
            db.commit()
            self.assertEqual({row.office_id for row in match_listings(db)}, {1, 2})
            db.info["office_id"] = 2
            removed = drop_listings_outside(db, set())
            self.assertEqual([row["title"] for row in removed], ["listing 2"])
            db.rollback()
        self.assertEqual(self.client.get("/api/admin/divar/colleagues", headers=second).json()["posts_url"], "")
        self.assertEqual(self.client.delete("/api/admin/divar/data", headers=second).status_code, 200)
        with self.sessions() as db:
            self.assertEqual([row.office_id for row in match_listings(db)], [1])
            self.assertEqual(db.get(DivarConnection, 1).posts_url, "office one link")
            audit = db.scalars(select(SuperadminAuditEvent).order_by(SuperadminAuditEvent.id)).all()
            self.assertEqual(
                [(event.actor, event.action, event.office_id) for event in audit],
                [
                    (settings.superadmin_username, "office_admin_phones_updated", 1),
                    (settings.superadmin_username, "office_created", 2),
                    (settings.superadmin_username, "office_telegram_updated", 2),
                ],
            )
            self.assertTrue(all(event.created_at for event in audit))

    def test_create_office_with_multiple_admin_phones(self):
        self.superadmin()
        response = self.post_office({"name": "Missing", "admin_phones": []})
        self.assertEqual(response.status_code, 422)
        response = self.post_office({
            "name": "Shared office",
            "admin_phones": [self.first_phone, "+۹۸ ۹۱۲ ۰۰۰ ۰۱۰۱", self.second_phone],
        })
        self.assertEqual(response.status_code, 201)
        office = response.json()
        self.assertEqual(office["admin_phones"], [self.first_phone, self.second_phone])
        self.assertNotIn("username", office)
        invalid = self.update_phones(office["id"], ["123"])
        self.assertEqual(invalid.status_code, 400)
        for phone in office["admin_phones"]:
            self.assertEqual(self.verify_admin(phone)["name"], "Shared office")

    def test_rename_office_preserves_existing_access_and_updates_session_names(self):
        self.superadmin()
        self.update_phones(1, [self.first_phone])
        admin_headers = self.headers(self.verify_admin(self.first_phone)["token"])
        agent = self.client.post("/api/admin/agents", headers=admin_headers, json={
            "name": "Agent", "phone": self.second_phone,
        }).json()
        login = self.client.post("/api/auth/agent", json=self.login_proof(self.second_phone, role="agent"))
        agent_headers = self.headers(login.json()["token"])
        with self.sessions.begin() as db:
            db.add(Listing(office_id=1, agent_id=agent["id"], divar_token="old-post", divar_url="test",
                           unique_code="12345678", title="Existing listing"))
        response = self.management.put(f"{self.offices_url}/1", json={
            "name": "  املاک نام جدید  ", "admin_phones": [self.first_phone],
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "id": 1, "name": "املاک نام جدید", "admin_phones": [self.first_phone], "description_template_enabled": True,
        })
        self.assertEqual(self.management.get(self.offices_url).json()[0]["name"], "املاک نام جدید")
        self.assertEqual(self.client.get("/api/auth/me", headers=admin_headers).json()["name"], "املاک نام جدید")
        self.assertEqual(self.client.get("/api/auth/me", headers=agent_headers).json()["office_name"], "املاک نام جدید")
        self.assertEqual([row["id"] for row in self.client.get("/api/admin/agents", headers=admin_headers).json()], [agent["id"]])
        self.assertEqual(self.client.get("/api/listings", headers=agent_headers).json()[0]["title"], "Existing listing")
        self.assertEqual(self.update_phones(1, [self.first_phone]).json()["name"], "املاک نام جدید")
        self.management.put(f"{self.offices_url}/1", json={"name": "املاک نام جدید", "admin_phones": [self.first_phone]})
        with self.sessions() as db:
            renamed = db.scalars(select(SuperadminAuditEvent).filter_by(action="office_renamed")).all()
            self.assertEqual([(event.actor, event.office_id) for event in renamed], [(settings.superadmin_username, 1)])

    def test_office_name_and_phone_update_is_atomic_validated_and_protected(self):
        path = f"{self.offices_url}/1"
        body = {"name": "Updated", "admin_phones": [self.second_phone]}
        self.assertEqual(self.management.put(path, json=body).status_code, 401)
        self.superadmin()
        self.update_phones(1, [self.first_phone])
        existing = self.management.get(self.offices_url).json()[0]
        admin_headers = self.headers(self.verify_admin(self.first_phone)["token"])
        self.assertEqual(self.client.put(path, json=body, headers=admin_headers).status_code, 404)
        self.assertEqual(self.management.put(path, json=body, headers={"Origin": "https://app.example.test"}).status_code, 403)
        self.assertEqual(self.management.put(f"{self.offices_url}/9999", json=body).status_code, 404)
        for invalid, status in [
            ({"name": "   ", "admin_phones": [self.second_phone]}, 400),
            ({"name": "", "admin_phones": [self.second_phone]}, 422),
            ({"name": "x" * 121, "admin_phones": []}, 422),
            ({"name": None, "admin_phones": []}, 422),
            ({"name": "Updated", "admin_phones": ["123"]}, 400),
            ({"name": "Updated"}, 422),
        ]:
            with self.subTest(invalid=invalid):
                self.assertEqual(self.management.put(path, json=invalid).status_code, status)
                self.assertEqual(self.management.get(self.offices_url).json()[0], existing)
        response = self.management.put(path, json=body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"id": 1, **body, "description_template_enabled": True})
        self.assertEqual(self.client.get("/api/auth/me", headers=admin_headers).status_code, 401)
        self.assertEqual(self.verify_admin(self.second_phone)["name"], "Updated")

    def test_phone_format_is_validated_when_creating_and_editing_offices_and_agents(self):
        self.superadmin()
        self.assertEqual(self.update_phones(1, [self.first_phone]).status_code, 200)
        admin_headers = self.headers(self.verify_admin(self.first_phone)["token"])
        agents_url = "/api/admin/agents"
        created = self.client.post(agents_url, headers=admin_headers, json={
            "name": "First agent", "phone": "+۹۸ ۹۱۲-۰۰۰-۰۱۰۲",
        })
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["phone"], self.second_phone)
        agent_url = f"{agents_url}/{created.json()['id']}"

        for invalid in ("نام 09120000103", "02122223333", "+09120000103", "0912-000-103"):
            with self.subTest(phone=invalid):
                create_office = self.post_office({
                    "name": "Invalid office", "admin_phones": [self.first_phone, invalid],
                })
                self.assertEqual(create_office.status_code, 400)
                self.assertEqual(self.update_phones(1, [invalid]).status_code, 400)
                create_agent = self.client.post(agents_url, headers=admin_headers, json={
                    "name": "Invalid agent", "phone": invalid,
                })
                self.assertEqual(create_agent.status_code, 400)
                self.assertEqual(self.client.patch(agent_url, headers=admin_headers, json={
                    "phone": invalid,
                }).status_code, 400)

        offices_list = self.management.get(self.offices_url).json()
        self.assertEqual([office["admin_phones"] for office in offices_list], [[self.first_phone]])
        agents_list = self.client.get(agents_url, headers=admin_headers).json()
        self.assertEqual([agent["phone"] for agent in agents_list], [self.second_phone])

    def test_description_template_permission_is_scoped_to_office_and_rechecked_for_existing_sessions(self):
        self.superadmin()
        disabled = self.post_office({
            "name": "Disabled", "admin_phones": [self.first_phone],
        }).json()
        enabled = self.post_office({
            "name": "Enabled", "admin_phones": [self.second_phone], "description_template_enabled": True,
        }).json()
        self.assertFalse(disabled["description_template_enabled"])
        self.assertTrue(enabled["description_template_enabled"])
        disabled_headers = self.headers(self.verify_admin(self.first_phone)["token"])
        enabled_headers = self.headers(self.verify_admin(self.second_phone)["token"])
        path = "/api/admin/description-template"
        saved = {"llm_enabled": False, "system_prompt": "Keep the saved prompt"}

        def assert_denied():
            self.assertFalse(self.client.get("/api/auth/me", headers=disabled_headers).json()["description_template_enabled"])
            self.assertEqual(self.client.get(path, headers=disabled_headers).status_code, 403)
            self.assertEqual(self.client.put(path, headers=disabled_headers, json=saved).status_code, 403)
            self.assertEqual(self.client.patch(path, headers=disabled_headers, json={"llm_enabled": True}).status_code, 403)
            self.assertEqual(self.client.get(path, headers=enabled_headers).status_code, 200)
            self.assertEqual(self.client.get("/api/admin/agents", headers=disabled_headers).status_code, 200)

        assert_denied()
        update_path = f"{self.offices_url}/{disabled['id']}"
        body = {"name": disabled["name"], "admin_phones": disabled["admin_phones"], "description_template_enabled": True}
        self.assertEqual(self.client.put(update_path, headers=disabled_headers, json=body).status_code, 404)
        self.assertEqual(self.management.put(update_path, json=body).status_code, 200)
        self.assertTrue(self.client.get("/api/auth/me", headers=disabled_headers).json()["description_template_enabled"])
        self.assertEqual(self.client.put(path, headers=disabled_headers, json=saved).status_code, 200)
        # Older office/name and phone-only clients preserve this permission.
        self.assertTrue(self.management.put(update_path, json={
            "name": "Renamed", "admin_phones": disabled["admin_phones"],
        }).json()["description_template_enabled"])
        self.assertTrue(self.update_phones(disabled["id"], disabled["admin_phones"]).json()["description_template_enabled"])
        body.update(name="Renamed", description_template_enabled=False)
        self.assertEqual(self.management.put(update_path, json={**body, "admin_phones": ["123"]}).status_code, 400)
        self.assertEqual(self.client.get(path, headers=disabled_headers).json(), saved)
        self.assertEqual(self.management.put(update_path, json=body).status_code, 200)
        assert_denied()
        body["description_template_enabled"] = True
        self.assertEqual(self.management.put(update_path, json=body).status_code, 200)
        self.assertEqual(self.client.get(path, headers=disabled_headers).json(), saved)
        self.management.put(update_path, json=body)
        with self.sessions() as db:
            audit = db.scalars(select(SuperadminAuditEvent).filter_by(
                office_id=disabled["id"], action="office_template_access_updated",
            )).all()
            self.assertEqual(len(audit), 3)

    def test_shared_admin_phone_receives_permission_for_the_selected_office(self):
        self.superadmin()
        self.update_phones(1, [self.first_phone])
        second = self.post_office({
            "name": "Second", "admin_phones": [self.first_phone],
        }).json()
        choice = self.verify_admin(self.first_phone)
        first_headers = self.headers(self.choose_office(choice, 1).json()["token"])
        second_headers = self.headers(self.choose_office(choice, second["id"]).json()["token"])
        self.assertTrue(self.client.get("/api/auth/me", headers=first_headers).json()["description_template_enabled"])
        self.assertFalse(self.client.get("/api/auth/me", headers=second_headers).json()["description_template_enabled"])
        self.assertEqual(self.client.get("/api/admin/description-template", headers=first_headers).status_code, 200)
        self.assertEqual(self.client.get("/api/admin/description-template", headers=second_headers).status_code, 403)

    def test_shared_phone_selects_only_allowed_office_after_one_code(self):
        self.superadmin()
        self.assertEqual(self.update_phones(1, [self.first_phone]).status_code, 200)
        second = self.post_office({
            "name": "Second", "admin_phones": [self.first_phone],
        }).json()
        other = self.post_office({
            "name": "Other", "admin_phones": [self.second_phone],
        }).json()
        proof = self.login_proof(self.first_phone)
        response = self.client.post("/api/auth/admin", json=proof)
        self.assertEqual(response.status_code, 200)
        choice = response.json()
        self.assertNotIn("token", choice)
        self.assertEqual([office["id"] for office in choice["offices"]], [1, second["id"]])
        self.send_sms.assert_called_once()
        self.assertEqual(self.client.post("/api/auth/admin", json=proof).status_code, 401)
        self.assertEqual(self.client.get("/api/admin/agents", headers=self.headers(choice["selection_token"])).status_code, 403)
        self.assertEqual(self.choose_office(choice, other["id"]).status_code, 403)
        first_login = self.choose_office(choice, 1)
        second_login = self.choose_office(choice, second["id"])
        self.assertEqual(first_login.status_code, 200)
        self.assertEqual(second_login.status_code, 200)
        first_headers = self.headers(first_login.json()["token"])
        second_headers = self.headers(second_login.json()["token"])
        self.assertEqual(self.client.get("/api/auth/me", headers=second_headers).json()["name"], "Second")
        self.assertEqual(self.update_phones(1, []).status_code, 200)
        self.assertEqual(self.choose_office(choice, 1).status_code, 403)
        self.assertEqual(self.client.get("/api/admin/agents", headers=first_headers).status_code, 401)
        self.assertEqual(self.client.get("/api/admin/agents", headers=second_headers).status_code, 200)
        self.assertEqual(self.update_phones(1, [self.first_phone]).status_code, 200)
        self.assertEqual(self.client.get("/api/admin/agents", headers=first_headers).status_code, 401)

    def test_password_only_and_agent_otp_cannot_grant_admin_access(self):
        self.superadmin()
        unknown = self.client.post("/api/auth/admin/send-otp", json={"phone": self.first_phone})
        self.assertEqual(unknown.status_code, 404)
        self.assertNotIn("challenge_id", unknown.json())
        self.send_sms.assert_not_called()
        self.assertEqual(self.client.post("/api/auth/admin", json={"username": "admin", "password": "admin123"}).status_code, 422)
        legacy = self.headers(create_token("1", "admin", "Old office"))
        self.assertEqual(self.client.get("/api/admin/agents", headers=legacy).status_code, 401)
        self.assertEqual(self.update_phones(1, [self.first_phone]).status_code, 200)
        admin_headers = self.headers(self.verify_admin(self.first_phone)["token"])
        self.assertEqual(self.client.post("/api/admin/agents", headers=admin_headers, json={
            "name": "Agent with the same phone", "phone": self.first_phone,
        }).status_code, 201)
        self.clock += CODE_LIFETIME
        agent_proof = self.login_proof(self.first_phone, role="agent")
        self.assertEqual(self.client.post("/api/auth/admin", json=agent_proof).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/agent", json=agent_proof).status_code, 200)

    def test_sync_actions_only_affect_the_selected_office(self):
        from app.services.divar_import import office_sync

        jobs = {1: OfficeSync(1), 2: OfficeSync(2)}
        with patch("app.services.divar_import._office_jobs", jobs):
            for job in jobs.values():
                job.status.running = True
            office_sync(1).pause_sync()
            self.assertTrue(office_sync(1).status.paused)
            self.assertFalse(office_sync(2).status.paused)

    def test_agent_shared_phone_registration_selection_and_office_isolation(self):
        self.superadmin()
        self.update_phones(1, [self.first_phone])
        second = self.post_office({
            "name": "Second", "admin_phones": [self.first_phone],
        }).json()["id"]
        selection = self.verify_admin(self.first_phone)
        admins = [self.headers(self.choose_office(selection, office).json()["token"]) for office in (1, second)]
        phone = "09120000999"
        members = []
        for owner, headers in zip((1, second), admins):
            body = {"name": f"Agent in office {owner}", "phone": phone}
            response = self.client.post("/api/admin/agents", headers=headers, json=body)
            self.assertEqual(response.status_code, 201)
            members.append(response.json()["id"])
            self.assertEqual(self.client.post("/api/admin/agents", headers=headers, json=body).status_code, 409)
            self.assertEqual(len(self.client.get("/api/admin/agents", headers=headers).json()), 1)
        with self.sessions.begin() as db:
            for owner, member in zip((1, second), members):
                db.add(Listing(office_id=owner, agent_id=member, divar_token="same-post", divar_url="test",
                               unique_code=f"{owner:08d}", title=f"Office {owner}"))
        self.send_sms.reset_mock()
        proof = self.login_proof(phone, role="agent")
        response = self.client.post("/api/auth/agent", json=proof)
        self.assertEqual(response.status_code, 200)
        choice = response.json()
        self.assertNotIn("token", choice)
        self.assertEqual([office["id"] for office in choice["offices"]], [1, second])
        self.send_sms.assert_called_once()
        self.assertEqual(self.client.post("/api/auth/agent", json=proof).status_code, 401)
        self.assertEqual(self.client.get("/api/listings", headers=self.headers(choice["selection_token"])).status_code, 403)
        self.assertEqual(self.choose_office(choice, 1).status_code, 401)

        def choose(office, token=choice["selection_token"]):
            return self.client.post("/api/auth/agent/select-office", json={"office_id": office, "selection_token": token})

        self.assertEqual(choose(9999).status_code, 403)
        self.assertEqual(choose(1, selection["selection_token"]).status_code, 401)
        tokens = [self.headers(choose(owner).json()["token"]) for owner in (1, second)]
        for owner, headers in zip((1, second), tokens):
            session = self.client.get("/api/auth/me", headers=headers).json()
            self.assertEqual(session["name"], f"Agent in office {owner}")
            rows = self.client.get("/api/listings", headers=headers).json()
            self.assertEqual([row["title"] for row in rows], [f"Office {owner}"])
            other = self.client.get("/api/listings", headers=tokens[1 if owner == 1 else 0]).json()[0]
            self.assertEqual(self.client.delete(f"/api/listings/{other['id']}", headers=headers).status_code, 404)
            self.assertEqual(self.client.get("/api/admin/agents", headers=headers).status_code, 403)
        self.assertEqual(self.client.patch(f"/api/admin/agents/{members[0]}", headers=admins[1],
                                          json={"is_active": False}).status_code, 404)
        self.client.patch(f"/api/admin/agents/{members[0]}", headers=admins[0], json={"is_active": False})
        self.assertEqual(choose(1).status_code, 403)
        self.assertEqual(self.client.get("/api/listings", headers=tokens[0]).status_code, 401)
        self.assertEqual(self.client.get("/api/listings", headers=tokens[1]).status_code, 200)
        self.clock += CODE_LIFETIME
        remaining = self.client.post("/api/auth/agent", json=self.login_proof(phone, role="agent"))
        self.assertEqual(remaining.json()["name"], f"Agent in office {second}")

    def test_agent_phone_edits_are_unique_within_the_office(self):
        self.superadmin()
        self.update_phones(1, [self.first_phone])
        second = self.post_office({
            "name": "Second", "admin_phones": [self.first_phone],
        }).json()["id"]
        selection = self.verify_admin(self.first_phone)
        admins = [self.headers(self.choose_office(selection, owner).json()["token"]) for owner in (1, second)]
        first = self.client.post("/api/admin/agents", headers=admins[0], json={
            "name": "First", "phone": "09120000991",
        }).json()["id"]
        other = self.client.post("/api/admin/agents", headers=admins[1], json={
            "name": "Other", "phone": "09120000992",
        }).json()["id"]
        self.assertEqual(self.client.patch(f"/api/admin/agents/{other}", headers=admins[1],
                                          json={"phone": "+989120000991"}).status_code, 200)
        self.client.post("/api/admin/agents", headers=admins[0], json={"name": "Taken", "phone": "09120000993"})
        self.assertEqual(self.client.patch(f"/api/admin/agents/{first}", headers=admins[0],
                                          json={"phone": "09120000993"}).status_code, 409)
