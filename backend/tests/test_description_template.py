import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.bot.handlers import _send_details
from app.database import Base, get_db
from app.models import Agent, DescriptionTemplate, Office, OfficeAdminAccess
from app.routers.admin import router
from app.security import create_token
from app.services.archive import telegram_text_chunks
from app.services.divar import DivarPost
from app.services.listings import refresh_listing_content, register_listing
from app.services.llm import SYSTEM_PROMPT


class DescriptionTemplateTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        self.session = sessionmaker(bind=engine)
        self.db = self.session(info={"office_id": 1})
        self.addCleanup(self.db.close)
        self.db.add(Office(id=1, name="Test", description_template_enabled=True, admin_access=[
            OfficeAdminAccess(id="test-admin-access", phone="09120000004"),
        ]))
        self.db.commit()

        def test_db():
            with self.session() as db:
                yield db

        app = FastAPI()
        app.include_router(router, prefix="/api")
        app.dependency_overrides[get_db] = test_db
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.url = "/api/admin/description-template"
        token = create_token("test-admin-access", "admin", "Admin", verified_phone="09120000004")
        self.headers = {"Authorization": f"Bearer {token}"}

    def test_only_admin_can_read_or_save_settings(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)
        agent_headers = {"Authorization": f"Bearer {create_token('1', 'agent', 'Agent')}"}
        payload = {"llm_enabled": False, "system_prompt": "Keep this prompt"}
        self.assertEqual(self.client.get(self.url, headers=agent_headers).status_code, 403)
        self.assertEqual(self.client.put(self.url, headers=agent_headers, json=payload).status_code, 403)

        defaults = self.client.get(self.url, headers=self.headers)
        self.assertEqual(defaults.json(), {"llm_enabled": True, "system_prompt": SYSTEM_PROMPT.strip()})
        invalid = self.client.put(self.url, headers=self.headers, json={"llm_enabled": True, "system_prompt": "  "})
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.client.put(self.url, headers=self.headers, json=payload).status_code, 200)
        self.assertEqual(self.client.get(self.url, headers=self.headers).json(), payload)

    def test_partial_updates_save_the_toggle_and_prompt_independently(self):
        def patch_settings(body):
            return self.client.patch(self.url, headers=self.headers, json=body)

        self.assertEqual(self.client.patch(self.url, json={"llm_enabled": False}).status_code, 401)
        default = patch_settings({"llm_enabled": False})
        self.assertEqual(default.json(), {"llm_enabled": False, "system_prompt": SYSTEM_PROMPT.strip()})

        prompt = "پرامپت جدید"
        edited = patch_settings({"system_prompt": prompt})
        self.assertEqual(edited.json(), {"llm_enabled": False, "system_prompt": prompt})
        self.assertEqual(patch_settings({"system_prompt": "  "}).status_code, 400)
        enabled = patch_settings({"llm_enabled": True})
        self.assertEqual(enabled.json(), {"llm_enabled": True, "system_prompt": prompt})
        self.assertEqual(self.client.get(self.url, headers=self.headers).json(), enabled.json())

    async def test_registration_and_refresh_use_current_settings(self):
        raw_description = "  متراژ: ۱۲۰\n\nنورگیر و آرام\n"
        post = DivarPost(
            title="فروش آپارتمان",
            description=raw_description,
            area=120,
            price=400_000,
            bedrooms=2,
            building_year=1400,
            image_urls=[],
            specs=[],
            category="residential",
            deal_type="sell",
        )
        agent = Agent(name="Test agent", phone="09120000000")
        self.db.add(agent)
        self.db.commit()
        self.db.refresh(agent)

        prompt = "توضیحات را در یک خط بنویس.\nلحن را حفظ کن."
        disabled = {"llm_enabled": False, "system_prompt": prompt}
        self.assertEqual(self.client.put(self.url, headers=self.headers, json=disabled).status_code, 200)
        with (
            patch("app.services.listings.fetch_divar_post", new_callable=AsyncMock) as fetch,
            patch("app.services.listings.archive_text", new_callable=AsyncMock) as archive_text,
            patch("app.services.llm.settings.llm_api_key", "test-key"),
            patch("app.services.llm.OpenAI") as openai,
        ):
            fetch.return_value = post
            listing, warnings = await register_listing(self.db, agent, "https://divar.ir/v/abcd1234")
            openai.assert_not_called()
            self.assertFalse(listing.llm_used)
            self.assertEqual(warnings, [])

            bot = AsyncMock()
            with patch("app.bot.handlers.SessionLocal", self.session):
                await _send_details(123, listing.unique_code, SimpleNamespace(bot=bot, bot_data={"office_id": 1}))
            self.assertIn(raw_description, bot.send_message.await_args_list[0].args[1])

            enabled = {**disabled, "llm_enabled": True}
            self.assertEqual(self.client.put(self.url, headers=self.headers, json=enabled).status_code, 200)
            complete = openai.return_value.chat.completions.create
            complete.return_value.choices[0].message.content = "نورگیر"
            fetch.return_value = replace(post, title="فروش آپارتمان نورگیر")
            self.assertTrue(await refresh_listing_content(self.db, listing))
            self.assertEqual(
                complete.call_args.kwargs["messages"],
                [{"role": "system", "content": prompt}, {"role": "user", "content": raw_description}],
            )
            self.assertTrue(listing.llm_used)
            archive_text.assert_awaited_once_with(listing.structured_text)
            self.assertIn("📝 توضیحات\nنورگیر\n", archive_text.await_args.args[0])

            self.assertEqual(self.client.put(self.url, headers=self.headers, json=disabled).status_code, 200)
            fetch.return_value = replace(post, title="فروش واحد مسکونی")
            self.assertTrue(await refresh_listing_content(self.db, listing))
            complete.assert_called_once()
            self.assertFalse(listing.llm_used)
            self.assertIn(raw_description, archive_text.await_args.args[0])

    async def test_office_permission_controls_registration_and_refresh(self):
        post = DivarPost(
            title="فروش آپارتمان",
            description="نورگیر و آرام\n نزدیک مترو",
            area=120,
            price=400_000,
            bedrooms=2,
            building_year=1400,
            image_urls=[],
            specs=[],
            category="residential",
            deal_type="sell",
        )
        prompt = "توضیحات دفتر دوم را خلاصه کن."
        agent = Agent(office_id=2, name="Second office agent", phone="09120000001")
        self.db.add_all([
            Office(id=2, name="Second office", description_template_enabled=False),
            DescriptionTemplate(id=2, llm_enabled=True, system_prompt=prompt),
            agent,
        ])
        self.db.commit()

        with (
            patch("app.services.listings.fetch_divar_post", new_callable=AsyncMock) as fetch,
            patch("app.services.listings.archive_text", new_callable=AsyncMock) as archive_text,
            patch("app.services.llm.settings.llm_api_key", "test-key"),
            patch("app.services.llm.OpenAI") as openai,
        ):
            # The session is scoped to the enabled office; use the listing's actual office.
            fetch.return_value = post
            listing, warnings = await register_listing(self.db, agent, "https://divar.ir/v/abcd1234")
            self.assertEqual(listing.office_id, 2)
            self.assertEqual(warnings, [])
            self.assertFalse(listing.llm_used)
            self.assertIn(post.description, listing.structured_text)

            fetch.return_value = replace(post, title="فروش واحد مسکونی")
            self.assertTrue(await refresh_listing_content(self.db, listing))
            openai.assert_not_called()
            self.assertFalse(listing.llm_used)
            self.assertIn(post.description, archive_text.await_args.args[0])

            with self.session.begin() as db:
                db.get(Office, 2).description_template_enabled = True

            complete = openai.return_value.chat.completions.create
            complete.return_value.choices[0].message.content = "نزدیک مترو"
            fetch.return_value = replace(post, title="فروش آپارتمان نزدیک مترو")
            self.assertTrue(await refresh_listing_content(self.db, listing))
            complete.assert_called_once()
            self.assertEqual(
                complete.call_args.kwargs["messages"],
                [{"role": "system", "content": prompt}, {"role": "user", "content": post.description}],
            )
            self.assertTrue(listing.llm_used)

    def test_long_telegram_text_preserves_all_chunks(self):
        text = "ویژگی‌های آگهی\n" * 800
        chunks = list(telegram_text_chunks(text))
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 4000 for chunk in chunks))
        self.assertEqual("".join(chunks), text)
