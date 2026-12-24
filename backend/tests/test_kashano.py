import unittest
from datetime import date
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.bot.handlers import _send_details
from app.database import Base
from app.errors import AppError
from app.models import Agent, KashanoConnection, Listing, Office, OfficeAdminAccess
from app.services import kashano_sync as sync
from app.services.kashano import KashanoSnapshot, entry_from_row, jalali_date, parse_detail, secure_image_url
from app.services.kashano_browser import _read_list_response, date_filter
from app.services.divar_import import drop_listings_outside
from app.services.llm import compose_listing_text, listing_preview
from app.services.matching import match_listings


DAY = date(2026, 12, 23)


def sample(identity="file-a", kind="EDARI", deal="MORTGAGE_RENT"):
    return {"age": 1400, "eType": kind, "size": 65, "rooms": 2, "sanadState": "MASKOONI",
            "facilities": ["ASANSOR"], "lead": {"_id": identity, "dType": deal, "sortTime": "2026-12-23T08:00:00Z",
            "price": {"rahn": 500_000_000, "rent": 50_000_000, "canExchange": True, "total": 23_000_000_000}}}


def item(identity="file-a", kind="EDARI", deal="MORTGAGE_RENT"):
    title = ("فروش " if deal in {"SALE", "SALE_OR_EXCHANGE"} else "رهن و اجاره ") + ("اداری" if kind == "EDARI" else "آپارتمان")
    return parse_detail(entry_from_row(sample(identity, kind, deal)),
        f"{title} در جردن\n1405/10/02\nکد ملک:\n12345\nنوع سند:\nمسکونی\nزیربنا:\n65\n"
        "توضیحات\nقابل تبدیل تا 300 میلیون رهن 55 میلیون اجاره\nیادداشت شخصی\nشماره شخصی", [])


class KashanoParserTests(unittest.IsolatedAsyncioTestCase):
    def test_apartment_uses_valid_building_area(self):
        row = sample(kind="APARTMENT", deal="SALE_OR_EXCHANGE")
        text = "فروش آپارتمان در ده ونک\nکد ملک:\n2396490\n"
        cases = (
            (0, 85, "زیربنا:\n۸۵", 85),
            (90, 85, "زیربنا:\n۹۰", 85),
            (None, 0, "زیربنا: ۸۵٫۵ متر مربع", 85.5),
            (65, None, "", 65),
            (0, None, "زیربنا: ۰ متر", None),
        )
        for size, size_subs, details, expected in cases:
            with self.subTest(size=size, size_subs=size_subs, details=details):
                entry = entry_from_row(row | {"size": size, "sizeSubs": size_subs})
                post = parse_detail(entry, text + details, []).post
                self.assertEqual(post.area, expected)
                preview = listing_preview(compose_listing_text(post, ""))
                if expected is None:
                    self.assertIn("متراژ: نامشخص", preview)
                else:
                    self.assertIn(f"متراژ: {expected:g} متر", preview)

    def test_land_area_stays_separate_from_building_area(self):
        row = sample(kind="VILA", deal="SALE_OR_EXCHANGE") | {"size": 250, "sizeSubs": 85}
        specs = "\nکد ملک:\n12345\nمتراژ زمین: ۲۵۰ متر\nزیربنا: ۸۵ متر"
        villa = parse_detail(entry_from_row(row), "فروش ویلا در ونک" + specs, []).post
        self.assertEqual(villa.area, 85)
        self.assertEqual(dict(villa.specs)["مساحت زمین"], "250 متر")
        self.assertIn("متراژ: 85 متر", listing_preview(compose_listing_text(villa, "")))
        entry = entry_from_row(row | {"eType": "KOLANGI", "fitfor": ["USAGE_RESIDENT"]})
        lot = parse_detail(entry, "فروش کلنگی در ونک" + specs, []).post
        self.assertEqual(lot.area, 250)
        self.assertEqual(dict(lot.specs)["زیربنا"], "85 متر")
        self.assertIn("متراژ: 250 متر", listing_preview(compose_listing_text(lot, "")))

    def test_exact_taxonomy_and_rent_conversion(self):
        for kind, expected in (("APARTMENT", "residential"), ("EDARI", "commercial")):
            for deal, deal_type in (("SALE_OR_EXCHANGE", "sell"), ("MORTGAGE_RENT", "rent")):
                post = item(kind=kind, deal=deal).post
                self.assertEqual((post.category, post.deal_type), (expected, deal_type))
        post = item().post
        self.assertEqual((post.deposit_min, post.deposit_max), (300_000_000, 500_000_000))
        self.assertEqual((post.rent_min, post.rent_max), (50_000_000, 55_000_000))
        self.assertNotIn("شماره شخصی", post.description)
        self.assertEqual(post.building_year, 1400)
        self.assertEqual(item(deal="SALE_OR_EXCHANGE").post.price, 23_000_000_000)
        self.assertEqual(entry_from_row(sample(deal="ADVANCE_SALE")).deal_type, "sell")
        self.assertEqual(entry_from_row(sample(deal="UNKNOWN_TYPE")).deal_type, "")
        self.assertEqual(secure_image_url("http://pics.kashano.ir/photo.jpg"), "https://pics.kashano.ir/photo.jpg")
        self.assertIsNone(secure_image_url("http://127.0.0.1/photo.jpg"))

    async def test_date_filter_and_incomplete_page(self):
        self.assertEqual(jalali_date("۱۴۰۵/۱۰/۰۲"), DAY)
        self.assertEqual(date_filter(DAY), "1797971400000")
        class FakeResponse:
            ok = True
            url = "https://www.kashano.ir/api/leads?sources=kashano,mine&archiveLabel=LABEL_ACTIVE&dateFrom=1797971400000&first=0&count=50"
            async def json(self):
                return [sample()]
        rows, count = await _read_list_response(FakeResponse(), None, DAY)
        self.assertEqual((len(rows), count), (1, 50))
        with self.assertRaises(AppError):
            await _read_list_response(FakeResponse(), rows[-1], DAY)
        response = FakeResponse()
        response.url = response.url.replace("first=0", "_id=file-a&sortTime=2026-12-23T08%3A00%3A00Z")
        await _read_list_response(response, rows[-1], DAY)


class KashanoSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, autoflush=False)
        self.cipher = Fernet(Fernet.generate_key())
        self.patches = [patch.object(sync, "SessionLocal", self.sessions), patch.object(sync, "_cipher", return_value=self.cipher),
                        patch.object(sync, "rewrite_description", new_callable=AsyncMock, side_effect=lambda text, _: (text, False)),
                        patch.object(sync, "archive_configured", return_value=False)]
        for p in self.patches:
            p.start()
        with self.sessions() as db:
            db.add_all([Office(id=1, name="دفتر یک"), Office(id=2, name="دفتر دو")]); db.flush()
            db.add_all([OfficeAdminAccess(office_id=1, phone="09120000000"), OfficeAdminAccess(office_id=2, phone="09130000000")])
            db.add_all([Agent(id=1, office_id=1, name="یک", phone="09120000001"), Agent(id=2, office_id=2, name="دو", phone="09130000001")]); db.flush()
            db.add_all([
                self.old(1, "divar", "divar-id", "11111111"),
                self.old(1, "kashano", "kashano:file-a", "22222222"),
                self.old(1, "kashano", "kashano:missing", "33333333"),
                self.old(2, "kashano", "kashano:file-a", "44444444"),
            ])
            db.commit()
        sync.save_settings(1, sync.KashanoSettingsIn(url="https://www.kashano.ir/", username="09120000001", password="test-secret", start_date="1405/10/02", consultant_id=1))

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.engine.dispose()

    @staticmethod
    def old(owner, source, ref, code):
        return Listing(office_id=owner, agent_id=owner, source=source, divar_token=ref, divar_url="https://example.test/",
                       title="قبل", unique_code=code, structured_text="قبل")

    def own_run(self):
        with self.sessions() as db:
            config = db.get(KashanoConnection, 1)
            config.sync_id, config.lease_until, config.phase = "run1", int(time()) + 600, "listing"
            db.commit()

    async def test_complete_reconciliation_preserves_other_sources_and_offices(self):
        self.own_run()
        with patch.object(sync, "read_snapshot", new_callable=AsyncMock, return_value=KashanoSnapshot([item(), item("file-new")], {"file-a", "file-new"}, [])):
            await sync._run(1, "run1")
        with self.sessions() as db:
            rows = {r.unique_code: r for r in db.query(Listing).all()}
            self.assertNotIn("33333333", rows)
            self.assertIn("11111111", rows)
            self.assertIn("44444444", rows)
            self.assertEqual(rows["22222222"].deposit, 500_000_000)
            self.assertEqual(rows["22222222"].consultant_phone, "09120000001")
            self.assertEqual(len(rows), 4)
            self.assertNotEqual(db.get(KashanoConnection,1).encrypted_password, "test-secret")
        status = sync.status(1)
        self.assertTrue(status.report.complete)
        self.assertEqual((status.report.added, status.report.updated, status.report.removed), (1, 1, 1))
        self.assertNotIn("test-secret", status.model_dump_json())

    async def test_refresh_repairs_saved_zero_area_and_matches_filter(self):
        self.own_run()
        with self.sessions() as db:
            old = db.query(Listing).filter_by(unique_code="22222222").one()
            old.area = 0
            old.structured_text = "فروش آپارتمان در ده ونک\n\n📐 متراژ: 0 متر"
            db.commit()
        row = sample(kind="APARTMENT", deal="SALE_OR_EXCHANGE") | {"size": 0, "sizeSubs": 85}
        corrected = parse_detail(entry_from_row(row), "فروش آپارتمان در ده ونک\nکد ملک:\n2396490\nزیربنا: ۸۵", [])
        snapshot = KashanoSnapshot([corrected], {"file-a", "missing"}, [])
        with patch.object(sync, "read_snapshot", new_callable=AsyncMock, return_value=snapshot):
            await sync._run(1, "run1")
        with self.sessions() as db:
            matches = match_listings(db, area=(80, 90), office=1)
            self.assertEqual([(listing.unique_code, listing.area) for listing in matches], [("22222222", 85)])
            self.assertIn("متراژ: 85 متر", listing_preview(matches[0].structured_text))

    async def test_telegram_details_show_kashano_code_for_an_existing_listing(self):
        with self.sessions() as db:
            kashano = db.query(Listing).filter_by(unique_code="22222222").one()
            kashano.source_code = "1120533"
            kashano.structured_text = "فروش آپارتمان\n\n📝 توضیحات\nمتراژ: ۸۵ متر\n\nکد: 22222222"
            divar = db.query(Listing).filter_by(unique_code="11111111").one()
            divar.structured_text = "فروش خانه\n\nکد: 11111111"
            db.commit()

        bot = AsyncMock()
        context = SimpleNamespace(bot=bot, bot_data={"office_id": 1})
        with (
            patch("app.bot.handlers.SessionLocal", self.sessions),
            patch("app.bot.handlers.send_listing_photos", new_callable=AsyncMock, return_value=True),
        ):
            await _send_details(123, "22222222", context)
            await _send_details(123, "11111111", context)

        kashano_text, divar_text = [call.args[1] for call in bot.send_message.await_args_list]
        self.assertIn("کد: 1120533", kashano_text)
        self.assertIn("📝 توضیحات\nمتراژ: ۸۵ متر", kashano_text)
        self.assertNotIn("22222222", kashano_text)
        self.assertIn("کد: 11111111", divar_text)

    async def test_failed_snapshot_and_scoped_manual_deletion(self):
        self.own_run()
        with patch.object(sync, "read_snapshot", new_callable=AsyncMock, side_effect=AppError("صفحه ناقص", 502)):
            await sync._run(1, "run1")
        self.assertEqual(sync.status(1).active_count, 2)
        self.assertFalse(sync.status(1).report.complete)
        with self.sessions(info={"office_id":1}) as db:
            drop_listings_outside(db, set()); db.commit()
        self.assertEqual(sync.status(1).active_count, 2)
        sync.delete_data(1)
        self.assertEqual(sync.status(1).active_count, 0)
        self.assertEqual(sync.status(2).active_count, 1)

    async def test_unclassified_but_present_listing_is_not_deleted(self):
        self.own_run()
        snapshot = KashanoSnapshot([item()], {"file-a", "missing"}, ["EDARI / UNKNOWN_TYPE"])
        with patch.object(sync, "read_snapshot", new_callable=AsyncMock, return_value=snapshot):
            await sync._run(1, "run1")
        result = sync.status(1)
        self.assertTrue(result.report.complete)
        self.assertEqual((result.active_count, result.report.skipped, result.report.removed), (2, 1, 0))

    async def test_confirmed_empty_snapshot_removes_all_kashano_only(self):
        self.own_run()
        with patch.object(sync, "read_snapshot", new_callable=AsyncMock, return_value=KashanoSnapshot([], set(), [])):
            await sync._run(1, "run1")
        self.assertEqual(sync.status(1).report.removed, 2)
        with self.sessions() as db:
            self.assertEqual({row.unique_code for row in db.query(Listing).all()}, {"11111111", "44444444"})
