import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from telegram.error import RetryAfter

from app.bot.handlers import _save, _send_details, _session, _show_matches, on_text
from app.bot.photos import send_listing_photos
from app.database import Base, _migrate_buyer_sessions
from app.models import Agent, BuyerSession, Listing, Office, OfficeTelegramBot
from app.schemas import TelegramFilterSettings
from app.services.archive import set_bot
from app.services.telegram_bots import token_cipher
from app.services.telegram_filters import get_filter_settings, save_filter_settings
import test_offices


class TelegramManagementTest(unittest.TestCase):
    def test_create_office_attaches_valid_bot_and_rejects_bad_tokens_without_creating_offices(self):
        office_test = test_offices.OfficesTest()
        self.addCleanup(office_test.doCleanups)
        office_test.setUp()
        office_test.superadmin()
        client = office_test.management
        url = office_test.offices_url
        token = "123456789:mock-not-a-live-token-unique"
        body = {"name": "New office", "admin_phones": [office_test.first_phone], "telegram_bot_token": token}

        with patch("app.services.telegram_bots.identify_bot", new=AsyncMock(return_value=(123456789, "Test", "ExampleBot"))):
            created = client.post(url, json=body)
            self.assertEqual(created.status_code, 201)
            self.assertNotIn(token, created.text)
            office_id = created.json()["id"]
            status = client.get(f"{url}/{office_id}/telegram").json()
            self.assertEqual((status["enabled"], status["username"]), (True, "ExampleBot"))
            self.assertEqual(client.post(url, json={**body, "name": "Duplicate"}).status_code, 409)

        with patch("app.services.telegram_bots.identify_bot", new=AsyncMock(side_effect=HTTPException(503, "Offline"))):
            self.assertEqual(client.post(url, json={**body, "name": "Offline"}).status_code, 503)
        self.assertEqual(client.post(url, json={**body, "name": "Invalid", "telegram_bot_token": "invalid"}).status_code, 400)
        with patch("app.services.telegram_bots.identify_bot", new=AsyncMock()) as identify:
            no_token = {"name": "Without bot", "admin_phones": body["admin_phones"]}
            self.assertEqual(client.post(url, json=no_token).status_code, 422)
            for value, expected_status in [(None, 422), ("", 422), (" \t ", 400)]:
                with self.subTest(value=value):
                    response = client.post(url, json={**no_token, "telegram_bot_token": value})
                    self.assertEqual(response.status_code, expected_status)
            identify.assert_not_awaited()
        self.assertEqual([office["id"] for office in client.get(url).json()], [1, office_id])

    def test_only_superadmin_can_assign_a_bot_and_the_token_is_write_only(self):
        office_test = test_offices.OfficesTest()
        self.addCleanup(office_test.doCleanups)
        office_test.setUp()
        client = office_test.management
        url = f"{office_test.offices_url}/1/telegram"
        token = "123456789:mock-not-a-live-token-unique"
        settings = {"token": token, "enabled": True}
        self.assertEqual(client.put(url, json=settings).status_code, 401)
        office_test.superadmin()
        second = office_test.post_office({
            "name": "Second", "admin_phones": [office_test.second_phone],
        }).json()["id"]
        with patch("app.services.telegram_bots.identify_bot", new=AsyncMock(return_value=(123456789, "Test", "ExampleBot"))):
            assigned = client.put(url, json=settings)
            self.assertEqual(assigned.status_code, 200)
            self.assertEqual(assigned.json()["username"], "ExampleBot")
            self.assertNotIn(token, assigned.text)
            self.assertEqual(client.put(f"{office_test.offices_url}/{second}/telegram", json=settings).status_code, 409)
        self.assertEqual(client.put(url, json={"enabled": False}).status_code, 200)
        with office_test.sessions() as db:
            config = db.get(OfficeTelegramBot, 1)
            self.assertFalse(config.enabled)
            self.assertNotEqual(config.encrypted_token, token)
            self.assertEqual(token_cipher().decrypt(config.encrypted_token.encode()).decode(), token)


class TelegramOfficeIsolationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", poolclass=StaticPool)
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine)
        with self.sessions.begin() as db:
            db.add_all([Office(id=1, name="First"), Office(id=2, name="Second")])

    def test_existing_buyer_session_is_migrated_and_kept_separate(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE buyer_sessions")
            connection.exec_driver_sql("CREATE TABLE buyer_sessions AS SELECT 1 AS id, 42 AS telegram_user_id, 42 AS chat_id, 'price' AS step")
            for column in BuyerSession.__table__.columns:
                if column.name in {"id", "office_id", "telegram_user_id", "chat_id", "step", "filter_menu"}:
                    continue
                default = "0" if not column.nullable else "NULL"
                if column.name == "updated_at":
                    default = "'2026-01-01 00:00:00'"
                connection.exec_driver_sql(f"ALTER TABLE buyer_sessions ADD COLUMN {column.name} DEFAULT {default}")
            connection.exec_driver_sql("CREATE UNIQUE INDEX old_buyer_index ON buyer_sessions(telegram_user_id)")
            _migrate_buyer_sessions(connection)
            _migrate_buyer_sessions(connection)
        with patch("app.bot.handlers.SessionLocal", self.sessions):
            first = _session(1, 42, 42)
            second = _session(2, 42, 42)
            self.assertEqual((first.step, second.step), ("price", "idle"))
            self.assertIsNone(first.filter_menu)
            second.step = "area"
            _save(second)
            self.assertEqual((_session(1, 42, 42).step, _session(2, 42, 42).step), ("price", "area"))

    async def test_bot_uses_office_filters_and_keeps_a_displayed_choice_valid(self):
        def save_config(revision, **changes):
            with self.sessions() as db:
                options = get_filter_settings(db, 1).options.model_dump()
                settings = TelegramFilterSettings(options={**options, **changes}, revision=revision)
                self.assertIsNotNone(save_filter_settings(db, 1, settings))

        async def press(office, text, user=42):
            message = SimpleNamespace(text=text, reply_text=AsyncMock())
            update = SimpleNamespace(
                effective_chat=SimpleNamespace(type="private", id=user),
                effective_user=SimpleNamespace(id=user),
                message=message,
            )
            await on_text(update, SimpleNamespace(bot_data={"office_id": office}))
            keyboard = message.reply_text.await_args.kwargs["reply_markup"].keyboard
            return [button.text for row in keyboard for button in row]

        save_config(
            0,
            buy_area=[{"minimum": 200, "maximum": 250}],
            buy_prices=[70_000_000_000],
            rent_area=[{"minimum": 30, "maximum": 40}],
            deposits=[1_500_000_000],
            rents=[35_000_000],
        )
        with patch("app.bot.handlers.SessionLocal", self.sessions):
            await press(1, "خرید")
            area = await press(1, "مسکونی")
            self.assertEqual(area[:3], ["250 متر به بالا", "200 تا 250 متر", "مهم نیست"])
            price = await press(1, "۲۵۰ متر به بالا")
            self.assertEqual(price[:3], ["تا 70 میلیارد تومان", "70 میلیارد به بالا", "مهم نیست"])
            save_config(1, buy_prices=[85_000_000_000])
            await press(1, "تا 70 میلیارد تومان")
            first = _session(1, 42, 42)
            self.assertEqual((first.area_min, first.area_max), (250, None))
            self.assertEqual((first.price_min, first.price_max), (None, 70_000_000_000))
            self.assertEqual(first.step, "age")
            self.assertIn("تا 85 میلیارد تومان", await press(1, "مرحله قبل"))

            await press(2, "خرید")
            self.assertIn("70 تا 90 متر", await press(2, "مسکونی"))
            self.assertIn("تا 50 میلیارد تومان", await press(2, "مهم نیست"))

            await press(1, "رهن و اجاره", user=43)
            rent_area = await press(1, "مسکونی", user=43)
            self.assertIn("30 تا 40 متر", rent_area)
            deposit = await press(1, "30 تا 40 متر", user=43)
            self.assertEqual(deposit[:3], ["1.5 میلیارد تومان", "بالای 1.5 میلیارد تومان", "مهم نیست"])
            rent = await press(1, "1.5 میلیارد تومان", user=43)
            self.assertEqual(rent[:4], ["بدون اجاره", "35 میلیون تومان", "35 میلیون تومان به بالا", "مهم نیست"])
            await press(1, "بدون اجاره", user=43)
            second = _session(1, 43, 43)
            self.assertEqual((second.deposit_min, second.deposit_max), (None, 1_500_000_000))
            self.assertEqual((second.rent_min, second.rent_max), (0, 0))

    async def test_search_and_details_are_restricted_to_the_bot_office(self):
        with self.sessions.begin() as db:
            db.add(Agent(id=2, office_id=2, phone="09120000000", name="Other office"))
            db.add(Listing(office_id=2, agent_id=2, unique_code="12345678", divar_token="test",
                           divar_url="test", title="Other listing", structured_text="Other listing"))
        bot = AsyncMock()
        context = SimpleNamespace(bot=bot, bot_data={"office_id": 1})
        with patch("app.bot.handlers.SessionLocal", self.sessions):
            await _send_details(42, "12345678", context)
            self.assertIn("پیدا نشد", bot.send_message.await_args.args[1])
            row = _session(1, 42, 42)
            await _show_matches(42, row, context)
            self.assertIn("پیدا نشد", bot.send_message.await_args.args[1])
            context.bot_data["office_id"] = 2
            await _send_details(42, "12345678", context)
            self.assertIn("Other listing", bot.send_message.await_args_list[-2].args[1])

    async def test_search_delivers_all_buy_and_rent_matches(self):
        result_count = 81
        codes: dict[str, set[str]] = {"sell": set(), "rent": set()}
        with self.sessions.begin() as db:
            db.add(Agent(id=1, office_id=1, phone="09120000000", name="Test agent"))
            for deal, offset in (("sell", 0), ("rent", 100)):
                for index in range(result_count):
                    code = f"{offset + index:08d}"
                    codes[deal].add(f"more:{code}")
                    db.add(Listing(
                        office_id=1, agent_id=1, unique_code=code, divar_token=f"test-{code}", divar_url="test",
                        title=f"Listing {code}", structured_text=f"Listing {code}", category="residential",
                        source="divar" if index % 2 == 0 else "kashano", deal_type=deal,
                        deposit_min=100_000_000, deposit_max=100_000_000, rent_min=5_000_000, rent_max=5_000_000,
                    ))

        for deal in codes:
            with self.subTest(deal=deal):
                bot = AsyncMock()
                if deal == "rent":
                    bot.send_message.side_effect = [None] * 16 + [RetryAfter(2)] + [None] * (result_count - 15)
                application = SimpleNamespace(running=True, create_task=lambda coro, **_: asyncio.create_task(coro))
                context = SimpleNamespace(bot=bot, bot_data={"office_id": 1}, application=application)
                update = SimpleNamespace(
                    effective_chat=SimpleNamespace(type="private", id=42), effective_user=SimpleNamespace(id=42),
                    message=SimpleNamespace(text="مهم نیست"),
                )
                with (
                    patch("app.bot.handlers.SessionLocal", self.sessions),
                    patch("app.bot.handlers.asyncio.sleep", new_callable=AsyncMock) as sleep,
                ):
                    row = _session(1, 42, 42)
                    row.step, row.deal_type, row.category = "bedrooms", deal, "residential"
                    row.rent_max = 8_000_000 if deal == "rent" else None
                    _save(row)
                    await on_text(update, context)
                    await context.bot_data["search_deliveries"][42]

                calls = bot.send_message.await_args_list
                self.assertIn(f"{result_count} ملک", calls[0].args[1])
                delivered = calls[1:]
                if deal == "rent":
                    sleep.assert_awaited_once_with(3)
                    self.assertEqual(delivered[15], delivered[16])
                    delivered = delivered[:15] + delivered[16:]
                else:
                    sleep.assert_not_awaited()
                self.assertCountEqual(
                    [call.kwargs["reply_markup"].inline_keyboard[0][0].callback_data for call in delivered],
                    codes[deal],
                )

    async def test_archive_file_is_uploaded_once_for_the_other_bot(self):
        archive = SimpleNamespace(id=1, get_file=AsyncMock(return_value=SimpleNamespace(
            download_as_bytearray=AsyncMock(return_value=bytearray(b"archived image")),
        )))
        bot = SimpleNamespace(id=2, send_photo=AsyncMock(return_value=SimpleNamespace(
            photo=[SimpleNamespace(file_id="destination-file-id")],
        )))
        set_bot(archive)
        self.addCleanup(set_bot, None)
        with patch("app.bot.photos.SessionLocal", self.sessions):
            for _ in range(2):
                self.assertTrue(await send_listing_photos(bot, 2, 42, [("archive-file-id", "")]))
        archive.get_file.assert_awaited_once_with("archive-file-id")
        self.assertEqual([call.args[1] for call in bot.send_photo.await_args_list],
                         [b"archived image", "destination-file-id"])


class TelegramPhotoDeliveryTest(unittest.IsolatedAsyncioTestCase):
    async def test_photo_order_and_album_sizes(self):
        for count, album_sizes in [(11, [10]), (12, [10, 2]), (30, [10, 10, 10])]:
            with self.subTest(count=count):
                file_ids = [f"photo-{index}" for index in range(count)]
                references = [(file_id, "") for file_id in file_ids]
                bot = SimpleNamespace(send_photo=AsyncMock(), send_media_group=AsyncMock(return_value=[]))
                with patch("app.bot.photos._photo", new=AsyncMock(side_effect=file_ids)):
                    self.assertTrue(await send_listing_photos(bot, 2, 42, references))

                albums = [request.args[1] for request in bot.send_media_group.await_args_list]
                self.assertEqual([len(album) for album in albums], album_sizes)
                delivered = [photo.media for album in albums for photo in album]
                delivered.extend(request.args[1] for request in bot.send_photo.await_args_list)
                self.assertEqual(delivered, file_ids)

    async def test_rate_limit_retries_only_the_affected_album(self):
        file_ids = [f"photo-{index}" for index in range(12)]
        bot = SimpleNamespace(send_media_group=AsyncMock(side_effect=[[], RetryAfter(4), []]))
        references = [(file_id, "") for file_id in file_ids]
        with (
            patch("app.bot.photos._photo", new=AsyncMock(side_effect=file_ids)),
            patch("app.bot.photos.asyncio.sleep", new=AsyncMock()) as sleep,
        ):
            self.assertTrue(await send_listing_photos(bot, 2, 42, references))

        sleep.assert_awaited_once_with(5)
        deliveries = [[photo.media for photo in request.args[1]] for request in bot.send_media_group.await_args_list]
        self.assertEqual(deliveries, [file_ids[:10], file_ids[10:], file_ids[10:]])
