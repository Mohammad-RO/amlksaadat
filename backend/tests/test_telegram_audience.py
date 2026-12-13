import asyncio
import unittest
from contextlib import asynccontextmanager
from io import BytesIO
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from telegram import Chat, User
from telegram.error import Forbidden, RetryAfter, TimedOut

from app.bot.handlers import register_handlers
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import (
    BuyerSession, Office, OfficeAdminAccess, OfficeTelegramBot, TelegramAudienceMember, TelegramBroadcast,
    TelegramBroadcastRecipient, utcnow,
)
from app.schemas import TelegramAudienceMessageOut
from app.security import create_token
from app.services import telegram_broadcasts


class TelegramAudienceTest(unittest.TestCase):
    path = "/api/admin/telegram-users"

    def setUp(self):
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine)
        with self.sessions.begin() as db:
            for office, bot_id in ((1, 101), (2, 102)):
                db.add(Office(id=office, name=f"Office {office}"))
                db.add(OfficeAdminAccess(id=str(office), office_id=office, phone=f"0912000000{office}"))
                db.add(OfficeTelegramBot(
                    office_id=office, bot_id=bot_id, username=f"Office{office}Bot",
                    name=f"Bot {office}", encrypted_token=f"encrypted-{office}", enabled=True,
                ))
            db.add_all([
                BuyerSession(office_id=1, telegram_user_id=23, chat_id=23),
                BuyerSession(office_id=1, telegram_user_id=24, chat_id=24),
            ])
            for office, bot, user, name in (
                (1, 101, 24, "=1+1"), (1, 100, 25, "Former bot"), (2, 102, 39, "Second office"),
            ):
                db.add(TelegramAudienceMember(
                    office_id=office, telegram_user_id=user, bot_id=bot, chat_id=user + 100,
                    full_name=name, username="contact", last_seen_at=utcnow(),
                ))

        def db_override():
            with self.sessions() as db:
                yield db

        override = patch.dict(app.dependency_overrides, {get_db: db_override})
        override.start()
        self.addCleanup(override.stop)
        key = patch.object(settings, "secret_key", "telegram-audience-tests")
        key.start()
        self.addCleanup(key.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def headers(self, office, role="admin"):
        token = create_token(str(office), role, role, verified_phone=f"0912000000{office}")
        return {"Authorization": f"Bearer {token}"}

    def broadcast(self, count, *, request_id=None, office=1):
        return self.client.post(f"{self.path}/broadcasts", headers=self.headers(office), json={
            "request_id": request_id or str(uuid4()), "bot_id": str(100 + office),
            "text": "آگهی جدید", "recipient_count": count,
        })

    def add_confirmed_users(self, users):
        with self.sessions.begin() as db:
            for user in users:
                db.add(TelegramAudienceMember(
                    office_id=1, telegram_user_id=user, bot_id=101, chat_id=user + 100,
                    full_name=f"Buyer {user}", last_seen_at=utcnow(),
                ))

    def test_broadcast_snapshots_the_whole_office_and_rejects_duplicate_active_jobs(self):
        latest = f"{self.path}/broadcasts/latest"
        self.assertEqual(self.client.get(latest).status_code, 401)
        self.assertEqual(self.client.get(latest, headers=self.headers(1, "agent")).status_code, 403)
        self.add_confirmed_users(range(1000, 1030))
        audience = self.client.get(self.path, headers=self.headers(1)).json()
        self.assertEqual((audience["total"], audience["reachable_total"], len(audience["users"])), (32, 31, 25))
        self.assertEqual(self.broadcast(30).status_code, 409)  # The preview count is out of date.
        self.assertIsNone(self.client.get(latest, headers=self.headers(1)).json())

        request_id = str(uuid4())
        queued = self.broadcast(31, request_id=request_id)
        self.assertEqual(queued.status_code, 202)
        self.assertEqual(queued.json()["status"], "queued")
        self.assertEqual(self.broadcast(31, request_id=request_id).json(), queued.json())
        self.assertEqual(self.broadcast(31).status_code, 409)
        self.assertEqual(self.broadcast(1, request_id=request_id, office=2).status_code, 409)
        self.assertIsNone(self.client.get(latest, headers=self.headers(2)).json())

        self.add_confirmed_users([3000])
        with self.sessions() as db:
            targets = db.query(TelegramBroadcastRecipient).filter_by(broadcast_id=request_id).all()
            self.assertEqual({row.telegram_user_id for row in targets}, {24, *range(1000, 1030)})

    def test_worker_resumes_remaining_users_and_does_not_repeat_uncertain_deliveries(self):
        self.add_confirmed_users([26, 27, 28])
        request_id = self.broadcast(4).json()["id"]
        clock = time() + 1
        stop = asyncio.Event()
        pauses = 0

        async def advance(_stop, seconds):
            nonlocal clock, pauses
            clock += seconds + 0.01
            pauses += 1
            with self.sessions() as db:
                if db.get(TelegramBroadcast, request_id).status == "completed" or pauses > 20:
                    stop.set()

        @asynccontextmanager
        async def open_bot(encrypted_token, bot_id):
            self.assertEqual((encrypted_token, bot_id), ("encrypted-1", 101))
            yield "mock-bot"

        with (
            patch.object(telegram_broadcasts, "SessionLocal", self.sessions),
            patch.object(telegram_broadcasts, "time", side_effect=lambda: clock),
            patch.object(telegram_broadcasts, "_pause", new=advance),
            patch.object(telegram_broadcasts, "open_office_bot", new=open_bot),
            patch.object(telegram_broadcasts, "deliver_text", new_callable=AsyncMock) as send,
        ):
            interrupted = telegram_broadcasts._claim_delivery()
            self.assertEqual(interrupted.telegram_user_id, 24)
            self.assertIsNone(telegram_broadcasts._claim_delivery())
            clock += telegram_broadcasts.CLAIM_SECONDS + 1
            send.side_effect = [
                RetryAfter(1), TelegramAudienceMessageOut(status="sent"),
                TelegramAudienceMessageOut(status="failed"), TelegramAudienceMessageOut(status="unknown"),
            ]
            asyncio.run(telegram_broadcasts.run_broadcasts(stop))
            self.assertEqual([call.args[1] for call in send.await_args_list], [126, 126, 127, 128])
            telegram_broadcasts._record_result(interrupted, "sent")

            next_job = self.broadcast(4).json()["id"]
            with self.sessions.begin() as db:
                db.get(OfficeTelegramBot, 1).enabled = False
            self.assertIsNone(telegram_broadcasts._claim_delivery())
            with self.sessions() as db:
                self.assertEqual(db.get(TelegramBroadcast, next_job).status, "stopped")

        with self.sessions() as db:
            job = db.get(TelegramBroadcast, request_id)
            self.assertEqual((job.status, job.sent, job.failed, job.unknown), ("completed", 1, 1, 2))
            self.assertEqual(job.message_text, "")

    def test_list_and_excel_are_office_scoped_and_export_telegram_text_safely(self):
        self.assertEqual(self.client.get(self.path).status_code, 401)
        self.assertEqual(self.client.get(f"{self.path}/export", headers=self.headers(1, "agent")).status_code, 403)
        data = self.client.get(self.path, headers=self.headers(1)).json()
        self.assertEqual((data["total"], data["bot_username"]), (2, "Office1Bot"))
        users = {item["telegram_user_id"]: item for item in data["users"]}
        self.assertEqual(set(users), {"23", "24"})
        self.assertFalse(users["23"]["verified_for_bot"])
        self.assertTrue(users["24"]["verified_for_bot"])
        self.assertEqual(users["24"]["full_name"], "=1+1")
        self.assertEqual(self.client.get(self.path, headers=self.headers(2)).json()["total"], 1)

        with self.sessions.begin() as db:
            for user in range(1000, 1026):
                db.add(BuyerSession(office_id=1, telegram_user_id=user, chat_id=user))
        page = self.client.get(f"{self.path}?page=2", headers=self.headers(1)).json()
        self.assertEqual((page["total"], page["page"], len(page["users"])), (28, 2, 3))

        export = self.client.get(f"{self.path}/export", headers=self.headers(1))
        self.assertEqual(export.status_code, 200)
        self.assertIn("telegram-users.xlsx", export.headers["content-disposition"])
        with ZipFile(BytesIO(export.content)) as xlsx:
            sheet = ElementTree.fromstring(xlsx.read("xl/worksheets/sheet1.xml"))
        namespace = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        self.assertEqual(len(sheet.findall(".//s:row", namespace)), 29)  # Header and both pages.
        self.assertEqual(sheet.findall(".//s:f", namespace), [])
        strings = [node.text for node in sheet.findall(".//s:t", namespace)]
        self.assertIn("=1+1", strings)
        self.assertIn("24", strings)
        self.assertNotIn("Second office", strings)

    def test_sending_checks_recipient_bot_and_deduplicates_even_after_a_timeout(self):
        def send(user, *, office=1, request=None, bot="101"):
            return self.client.post(f"{self.path}/{user}/messages", headers=self.headers(office), json={
                "request_id": request or str(uuid4()), "bot_id": bot, "text": "آگهی جدید",
            })

        with (
            patch("app.services.telegram_messages.Bot") as bot_class,
            patch("app.services.telegram_messages.token_cipher") as cipher,
            patch("app.services.telegram_messages.telegram_request"),
        ):
            cipher.return_value.decrypt.return_value = b"bot-credentials"
            bot = bot_class.return_value.__aenter__.return_value
            bot.id = 101
            bot.send_message = AsyncMock()
            self.assertEqual(send(39).status_code, 404)  # Recipient belongs to another office.
            self.assertEqual(send(23).status_code, 404)  # No verified conversation on this bot.
            self.assertEqual(send(25).status_code, 404)  # Recipient used a former bot.
            self.assertEqual(send(24, bot="100").status_code, 409)
            bot_class.assert_not_called()

            request_id = str(uuid4())
            self.assertEqual(send(24, request=request_id).json()["status"], "sent")
            self.assertEqual(send(24, request=request_id).json()["status"], "sent")
            self.assertEqual(send(25, request=request_id).status_code, 409)
            cipher.return_value.decrypt.assert_called_once_with(b"encrypted-1")
            bot.send_message.assert_awaited_once_with(chat_id=124, text="آگهی جدید", disable_web_page_preview=True)

            bot.send_message.side_effect = Forbidden("blocked")
            self.assertEqual(send(24).json()["status"], "failed")
            bot.send_message.side_effect = TimedOut()
            uncertain_id = str(uuid4())
            self.assertEqual(send(24, request=uncertain_id).json()["status"], "unknown")
            self.assertEqual(send(24, request=uncertain_id).json()["status"], "unknown")
            self.assertEqual(bot.send_message.await_count, 3)

    def test_private_updates_register_users_even_without_a_search_session(self):
        with patch("app.services.telegram_audience.SessionLocal", self.sessions):
            application = SimpleNamespace(
                bot_data={}, add_error_handler=lambda *_: None, add_handler=lambda *_args, **_kwargs: None,
            )
            with patch.object(application, "add_handler") as add_handler:
                register_handlers(application, 1)
            tracker = add_handler.call_args_list[0].args[0].callback
            self.assertEqual(add_handler.call_args_list[0].kwargs["group"], -1)
            context = SimpleNamespace(bot_data=application.bot_data, bot=SimpleNamespace(id=101))
            private = Chat(id=40, type="private")
            group = Chat(id=-42, type="group")

            async def interact():
                await tracker(SimpleNamespace(effective_chat=group, effective_user=User(41, "Group", False)), context)
                await tracker(SimpleNamespace(effective_chat=private, effective_user=User(40, "Old", False)), context)
                await tracker(
                    SimpleNamespace(effective_chat=private, effective_user=User(40, "New", False, username="latest")),
                    context,
                )

            asyncio.run(interact())
        with self.sessions() as db:
            self.assertIsNone(db.get(TelegramAudienceMember, (1, 41, 101)))
            member = db.get(TelegramAudienceMember, (1, 40, 101))
            self.assertEqual((member.full_name, member.username), ("New", "latest"))
            self.assertIsNone(db.query(BuyerSession).filter_by(telegram_user_id=40).one_or_none())
