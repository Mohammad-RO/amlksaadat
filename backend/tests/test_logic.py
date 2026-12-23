import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Agent, Listing
from app.bot.handlers import _caption, _preview_listing
from app.services.divar import category_from_payload, parse_divar_post, taxonomy_from_payload
from app.services.llm import compose_listing_text, images_belong_to_listing, listing_details, listing_preview
from app.services.matching import match_listings
from app.utils import (
    build_year_from_text,
    duplicate_message,
    extract_divar_token,
    format_toman_range,
    normalize_phone,
    parse_build_year,
)


SAMPLE = {
    "seo": {"title": "فروش آپارتمان سعادت‌آباد"},
    "sections": [
        {
            "widgets": [
                {
                    "widget_type": "LEGEND_TITLE_ROW",
                    "data": {"title": "۱۲۰ متر، دو خواب"},
                },
                {
                    "widget_type": "IMAGE_CAROUSEL",
                    "data": {
                        "items": [
                            {"image": {"url": "https://s100.divarcdn.com/static/photo/a.jpg?x=1"}},
                            {"image": {"url": "https://cdn.example.com/logo.png"}},
                        ]
                    },
                },
                {
                    "widget_type": "GROUP_INFO_ROW",
                    "data": {
                        "items": [
                            {"title": "متراژ", "value": "۱۲۰"},
                            {"title": "اتاق", "value": "۲"},
                        ]
                    },
                },
                {
                    "widget_type": "UNEXPANDABLE_ROW",
                    "data": {"title": "قیمت کل", "value": "۱۲٬۰۰۰٬۰۰۰٬۰۰۰ تومان"},
                },
                {
                    "widget_type": "UNEXPANDABLE_ROW",
                    "data": {"title": "قیمت هر متر", "value": "۱۰۰٬۰۰۰٬۰۰۰ تومان"},
                },
                {
                    "widget_type": "UNEXPANDABLE_ROW",
                    "data": {"title": "سال ساخت", "value": "۱۴۰۱"},
                },
                {
                    "widget_type": "DESCRIPTION_ROW",
                    "data": {"text": "آپارتمان نورگیر با بالکن، مناسب خانواده، طبقه سوم."},
                },
            ]
        }
    ],
}


class LogicTests(unittest.TestCase):
    def test_phone_and_token(self):
        self.assertEqual(normalize_phone("+98 912 123 4567"), "09121234567")
        self.assertEqual(normalize_phone("۰۹۱۲۱۲۳۴۵۶۷"), "09121234567")
        self.assertEqual(
            extract_divar_token("https://divar.ir/v/apartment/AbCdE1234?utm=1"),
            "AbCdE1234",
        )
        with self.assertRaises(ValueError):
            normalize_phone("12345")

    def test_duplicate_photo_sizes_collapse(self):
        payload = {
            "seo": {"title": "خانه"},
            "gallery": [
                "https://s100.divarcdn.com/static/photo/neda/webp_post/a/6639fed6-26d5-4d38-b198-83325805a1bc.webp",
                "https://s100.divarcdn.com/static/photo/neda/webp_thumbnail/b/6639fed6-26d5-4d38-b198-83325805a1bc.webp",
                "https://s100.divarcdn.com/static/photo/neda/webp_post/c/5e504121-6f1e-43d7-8ef5-0d46b0f635a0.webp",
                "https://s100.divarcdn.com/static/photo/neda/webp_thumbnail/d/5e504121-6f1e-43d7-8ef5-0d46b0f635a0.webp",
                "https://s100.divarcdn.com/static/photo/neda/post/e/6639fed6-26d5-4d38-b198-83325805a1bc.jpg",
                "https://mapimage.divarcdn.com/v8/mapimage?encrypted_data=abc",
                "https://s100.divarcdn.com/static/imgs/widget-icons/dark/icon_secondary/v1/parking.png",
            ],
        }
        post = parse_divar_post(payload)
        self.assertEqual(
            post.image_urls,
            [
                "https://s100.divarcdn.com/static/photo/neda/webp_post/a/6639fed6-26d5-4d38-b198-83325805a1bc.webp",
                "https://s100.divarcdn.com/static/photo/neda/webp_post/c/5e504121-6f1e-43d7-8ef5-0d46b0f635a0.webp",
            ],
        )

    def test_divar_parser_keeps_the_first_thirty_unique_photos(self):
        urls = [f"https://s100.divarcdn.com/static/photo/{index}.jpg" for index in range(31)]
        post = parse_divar_post({"gallery": [urls[0], *urls]})
        self.assertEqual(post.image_urls, urls[:30])

    def test_divar_parser(self):
        post = parse_divar_post(SAMPLE)
        self.assertEqual(post.area, 120)
        self.assertEqual(post.bedrooms, 2)
        self.assertEqual(post.price, 12_000_000_000)
        self.assertEqual(post.building_year, 1401)
        self.assertIn("نورگیر", post.description)
        self.assertEqual(post.image_urls, ["https://s100.divarcdn.com/static/photo/a.jpg"])
        self.assertEqual(
            post.specs,
            [
                ("متراژ", "۱۲۰"),
                ("اتاق", "۲"),
                ("قیمت کل", "۱۲٬۰۰۰٬۰۰۰٬۰۰۰ تومان"),
                ("قیمت هر متر", "۱۰۰٬۰۰۰٬۰۰۰ تومان"),
                ("سال ساخت", "۱۴۰۱"),
            ],
        )
        rendered = compose_listing_text(post, "متن تمیز توضیحات")
        self.assertIn("📐 متراژ: ۱۲۰", rendered)
        self.assertIn("📏 قیمت هر متر: ۱۰۰٬۰۰۰٬۰۰۰ تومان", rendered)
        self.assertIn("📝 توضیحات\nمتن تمیز توضیحات", rendered)
        self.assertNotIn("نورگیر", rendered)

    def test_duplicate_stamp(self):
        moment = datetime(2026, 11, 17, 6, 0, tzinfo=timezone.utc)
        text = duplicate_message("علی راد", moment)
        self.assertIn("علی راد", text)
        self.assertIn("این لینک را قبلاً وارد کرده است. تکراری است.", text)
        self.assertTrue(text.startswith("«"))
        self.assertTrue(text.endswith("»"))

    def test_listing_preview_stops_at_storage(self):
        full = "\n".join(
            [
                "فروش آپارتمان",
                "",
                "📐 متراژ: ۱۲۰",
                "🅿️ پارکینگ: دارد",
                "📦 انباری: دارد",
                "📄 سند: تک‌برگ",
                "",
                "📝 توضیحات",
                "متن کامل توضیحات",
                "",
                "کد: 12345678",
            ]
        )
        preview = _preview_listing(full)
        self.assertEqual(
            preview.splitlines(),
            [
                "فروش آپارتمان",
                "",
                "📐 متراژ: ۱۲۰",
                "🛏 اتاق: نامشخص",
                "🏢 طبقه: نامشخص",
                "🚪 تعداد واحد: نامشخص",
                "🏗️ ساخت: نامشخص",
                "💰 قیمت کل: نامشخص",
                "📏 قیمت هر متر: نامشخص",
            ],
        )
        details = listing_details(full)
        self.assertTrue(details.startswith(preview))
        self.assertEqual(details.count("فروش آپارتمان"), 1)
        self.assertIn("پارکینگ: دارد", details)
        self.assertIn("انباری: دارد", details)
        self.assertIn("سند: تک‌برگ", details)
        self.assertIn("📝 توضیحات\nمتن کامل توضیحات", details)
        self.assertIn("کد: 12345678", details)
        self.assertEqual(details.count("متراژ:"), 1)
        owned = "\n".join([full, "🖼 تصویرها برای همین ملک است؟: منفی"])
        self.assertNotIn("تصویرها برای همین ملک", listing_details(owned))
        self.assertTrue(images_belong_to_listing([("تصویرها برای همین ملک است؟", "بله")]))
        self.assertFalse(images_belong_to_listing([("تصویرها برای همین ملک است؟", "منفی")]))
        self.assertTrue(images_belong_to_listing([("متراژ", "۱۲۰")]))
        self.assertFalse(
            images_belong_to_listing([("تصویر\u200cها برای همین ملک است؟", "خیر")])
        )
        self.assertFalse(
            images_belong_to_listing([("تصاویر برای همین ملک است؟", "\u200fمنفی")])
        )
        stored = "\n".join([full, "• تصویر\u200cها برای همین ملک است؟: خیر"])
        hidden = listing_details(stored)
        self.assertNotIn("همین ملک", hidden)
        self.assertIn("• تصویر\u200cها برای همین ملک است؟: خیر", stored)
        self.assertIn("پارکینگ: دارد", hidden)
        self.assertIn("📐 متراژ: ۱۲۰", hidden)
        self.assertLessEqual(len(_caption("📐 متراژ: " + ("۱" * 2000))), 1024)
        rent = "\n".join(
            [
                "اجاره آپارتمان",
                "",
                "📐 متراژ: ۱۱۰",
                "💰 ودیعه: ۲٬۰۰۰٬۰۰۰٬۰۰۰ تومان",
                "💵 اجارهٔ ماهانه: ۱۲۰٬۰۰۰٬۰۰۰ تومان",
                "• ودیعه و اجاره: غیر قابل تبدیل",
                "🅿️ پارکینگ: دارد",
                "",
                "📝 توضیحات",
                "متن اجاره",
                "",
                "کد: 87654321",
            ]
        )
        rent_preview = _preview_listing(rent)
        self.assertEqual(
            rent_preview.splitlines(),
            [
                "اجاره آپارتمان",
                "",
                "📐 متراژ: ۱۱۰",
                "🛏 اتاق: نامشخص",
                "🏢 طبقه: نامشخص",
                "🚪 تعداد واحد: نامشخص",
                "🏗️ ساخت: نامشخص",
                "💰 ودیعه: ۲٬۰۰۰٬۰۰۰٬۰۰۰ تومان",
                "💵 اجاره ماهانه: ۱۲۰٬۰۰۰٬۰۰۰ تومان",
                "🔄 ودیعه و اجاره: غیر قابل تبدیل",
            ],
        )
        self.assertNotIn("قیمت کل", rent_preview)
        self.assertNotIn("قیمت هر متر", rent_preview)
        rent_details = listing_details(rent)
        self.assertTrue(rent_details.startswith(rent_preview))
        self.assertIn("پارکینگ: دارد", rent_details)
        self.assertEqual(rent_details.count("ودیعه:"), 1)
        self.assertEqual(rent_details.count("اجاره ماهانه:"), 1)

    def test_divar_category_field(self):
        cases = {
            "apartment-sell": ("residential", "sell"),
            "apartment-rent": ("residential", "rent"),
            "house-villa-sell": ("residential", "sell"),
            "house-villa-rent": ("residential", "rent"),
            "plot-old": ("residential", "sell"),
            "office-sell": ("commercial", "sell"),
            "office-rent": ("commercial", "rent"),
            "shop-sell": ("commercial", "sell"),
            "shop-rent": ("commercial", "rent"),
            "industry-agriculture-business-sell": ("commercial", "sell"),
            "industry-agriculture-business-rent": ("commercial", "rent"),
            "temporary-rent": ("", ""),
            "car-sell": ("", ""),
        }
        for slug, expected in cases.items():
            with self.subTest(category=slug):
                self.assertEqual(taxonomy_from_payload({"category": slug}), expected)

    def test_divar_category_field_priority_and_legacy_fallback(self):
        self.assertEqual(
            taxonomy_from_payload({"category": " OFFICE_RENT ", "webengage": {"cat_2": "residential-sell"}}),
            ("commercial", "rent"),
        )
        self.assertEqual(
            taxonomy_from_payload({"category": "real-estate", "webengage": {"cat_2": "residential-rent"}}),
            ("residential", "rent"),
        )
        self.assertEqual(
            taxonomy_from_payload({"category": {}, "webengage": {}, "analytics": {"cat2": "commercial-sell"}}),
            ("commercial", "sell"),
        )

    def test_divar_category(self):
        self.assertEqual(category_from_payload({"webengage": {"cat_2": "residential-sell"}}), "residential")
        self.assertEqual(category_from_payload({"analytics": {"cat2": "commercial-sell"}}), "commercial")
        self.assertEqual(category_from_payload({"webengage": {"cat_2": "residential-rent"}}), "residential")
        self.assertEqual(category_from_payload(SAMPLE), "")
        self.assertEqual(taxonomy_from_payload({"webengage": {"cat_2": "residential-sell"}}), ("residential", "sell"))
        self.assertEqual(taxonomy_from_payload({"webengage": {"cat_2": "commercial-rent"}}), ("commercial", "rent"))
        rent_payload = {
            "webengage": {"cat_2": "residential-rent"},
            "sections": [
                {
                    "widgets": [
                        {
                            "widget_type": "UNEXPANDABLE_ROW",
                            "data": {"title": "ودیعه", "value": "۲٬۰۰۰٬۰۰۰٬۰۰۰ تومان"},
                        },
                        {
                            "widget_type": "UNEXPANDABLE_ROW",
                            "data": {"title": "اجارهٔ ماهانه", "value": "۱۲۰٬۰۰۰٬۰۰۰ تومان"},
                        },
                        {
                            "widget_type": "UNEXPANDABLE_ROW",
                            "data": {"title": "متراژ", "value": "۱۱۰"},
                        },
                    ]
                }
            ],
        }
        rent_post = parse_divar_post(rent_payload)
        self.assertEqual(rent_post.deal_type, "rent")
        self.assertEqual(rent_post.category, "residential")
        self.assertEqual(rent_post.deposit, 2_000_000_000)
        self.assertEqual(rent_post.rent, 120_000_000)
        self.assertEqual(rent_post.deposit_min, 2_000_000_000)
        self.assertEqual(rent_post.deposit_max, 2_000_000_000)
        self.assertFalse(rent_post.rent_convertible)
        self.assertIsNone(rent_post.price)
        slider_payload = {
            "category": "apartment-rent",
            "sections": [
                {
                    "widgets": [
                        {
                            "widget_type": "RENT_SLIDER",
                            "data": {
                                "@type": "type.googleapis.com/widgets.RentSliderData",
                                "credit": {"value": "1000000000", "transformed_value": "7000000000"},
                                "rent": {"value": "180000000"},
                                "label": "برای تبدیل بکشید",
                            },
                        },
                        {
                            "widget_type": "GROUP_INFO_ROW",
                            "data": {
                                "items": [
                                    {"title": "متراژ", "value": "۱۳۵"},
                                    {"title": "اتاق", "value": "۲"},
                                ]
                            },
                        },
                    ]
                }
            ],
        }
        slider_post = parse_divar_post(slider_payload)
        self.assertEqual((slider_post.category, slider_post.deal_type), ("residential", "rent"))
        self.assertTrue(slider_post.rent_convertible)
        self.assertEqual(slider_post.deposit_min, 1_000_000_000)
        self.assertEqual(slider_post.deposit_max, 7_000_000_000)
        self.assertEqual(slider_post.rent_min, 0)
        self.assertEqual(slider_post.rent_max, 180_000_000)
        composed = compose_listing_text(slider_post, "توضیح کوتاه")
        self.assertIn("از ۱٬۰۰۰٬۰۰۰٬۰۰۰ تومان تا ۷٬۰۰۰٬۰۰۰٬۰۰۰ تومان", composed)
        self.assertIn("از ۱۸۰٬۰۰۰٬۰۰۰ تومان تا ۰ تومان", composed)
        self.assertIn("ودیعه و اجاره: قابل تبدیل", composed)
        preview = listing_preview(composed)
        self.assertIn("ودیعه:", preview)
        self.assertIn("اجاره ماهانه:", preview)
        self.assertNotIn("قیمت کل", preview)
        self.assertEqual(format_toman_range(1_000_000_000, 1_000_000_000), "۱٬۰۰۰٬۰۰۰٬۰۰۰ تومان")

    def test_build_year_text(self):
        self.assertEqual(parse_build_year("نوساز", now_year=1405), 1405)
        self.assertEqual(parse_build_year("۵ سال", now_year=1405), 1400)
        self.assertEqual(
            build_year_from_text("🏗️ سال ساخت: ۱۴۰۰\nکد: 11111111", now_year=1405),
            1400,
        )

    def test_match_band(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        agent = Agent(name="علی راد", phone="09120000000", is_active=True)
        db.add(agent)
        db.flush()

        def add(
            area,
            price,
            bedrooms,
            code,
            token,
            year=1402,
            category="residential",
            deal_type="sell",
            deposit=None,
            rent=None,
            deposit_min=None,
            deposit_max=None,
            rent_min=None,
            rent_max=None,
            rent_convertible=False,
        ):
            db.add(
                Listing(
                    agent_id=agent.id,
                    divar_url=f"https://divar.ir/v/{token}",
                    divar_token=token,
                    title="خانه",
                    area=area,
                    price=price,
                    bedrooms=bedrooms,
                    building_year=year,
                    category=category,
                    deal_type=deal_type,
                    deposit=deposit,
                    rent=rent,
                    deposit_min=deposit if deposit_min is None else deposit_min,
                    deposit_max=deposit if deposit_max is None else deposit_max,
                    rent_min=rent if rent_min is None else rent_min,
                    rent_max=rent if rent_max is None else rent_max,
                    rent_convertible=rent_convertible,
                    raw_description="",
                    structured_text=f"کد: {code}",
                    unique_code=code,
                    image_file_ids=[],
                    image_urls=[],
                    llm_used=False,
                )
            )

        add(120, 40_000_000_000, 2, "11111111", "token-hit", 1402)
        add(80, 40_000_000_000, 2, "22222222", "token-small", 1402)
        add(120, 40_000_000_000, 3, "33333333", "token-rooms", 1402)
        add(None, 40_000_000_000, 2, "44444444", "token-empty", 1402)
        add(120, 40_000_000_000, 4, "55555555", "token-four", 1402)
        add(120, 40_000_000_000, 5, "66666666", "token-five", 1370)
        add(300, 350_000_000_000, 2, "77777777", "token-large", 1405)
        add(50, 40_000_000_000, 2, "10101010", "token-office", 1402, "commercial")
        add(110, None, 2, "12121212", "token-rent", 1402, "residential", "rent", 2_000_000_000, 120_000_000)
        add(90, None, 2, "13131313", "token-rent-zero", 1402, "residential", "rent", 5_000_000_000, 0)
        add(
            135,
            None,
            2,
            "14141414",
            "token-rent-range",
            1402,
            "residential",
            "rent",
            1_000_000_000,
            0,
            deposit_min=1_000_000_000,
            deposit_max=7_000_000_000,
            rent_min=0,
            rent_max=180_000_000,
            rent_convertible=True,
        )
        db.commit()

        inside = match_listings(
            db,
            area=(110, 130),
            price=(30_000_000_000, 50_000_000_000),
            bedrooms=2,
            age=(0, 4),
            now_year=1405,
        )
        self.assertEqual([item.unique_code for item in inside], ["11111111"])
        more = match_listings(
            db,
            area=(110, 130),
            price=(30_000_000_000, 50_000_000_000),
            bedrooms=4,
            bedrooms_or_more=True,
            now_year=1405,
        )
        self.assertCountEqual([item.unique_code for item in more], ["55555555", "66666666"])
        skipped_area = match_listings(
            db,
            price=(30_000_000_000, 50_000_000_000),
            bedrooms=2,
            now_year=1405,
        )
        self.assertIn("44444444", [item.unique_code for item in skipped_area])
        old = match_listings(db, age=(30, None), now_year=1405)
        self.assertEqual([item.unique_code for item in old], ["66666666"])
        brand_new = match_listings(db, age=(0, 1), now_year=1405)
        self.assertEqual([item.unique_code for item in brand_new], ["77777777"])
        capped = [item.unique_code for item in match_listings(db, price=(None, 140_000_000_000), now_year=1405)]
        self.assertIn("11111111", capped)
        self.assertNotIn("77777777", capped)
        near_price = Listing(
            agent_id=agent.id,
            divar_url="https://divar.ir/v/token-near",
            divar_token="token-near",
            title="خانه",
            area=120,
            price=145_000_000_000,
            bedrooms=2,
            building_year=1402,
            category="residential",
            deal_type="sell",
            deposit_min=None,
            deposit_max=None,
            rent_min=None,
            rent_max=None,
            raw_description="",
            structured_text="کد: 88888888",
            unique_code="88888888",
            image_file_ids=[],
            image_urls=[],
            llm_used=False,
        )
        near_area = Listing(
            agent_id=agent.id,
            divar_url="https://divar.ir/v/token-edge",
            divar_token="token-edge",
            title="خانه",
            area=94,
            price=40_000_000_000,
            bedrooms=2,
            building_year=1402,
            category="residential",
            deal_type="sell",
            deposit_min=None,
            deposit_max=None,
            rent_min=None,
            rent_max=None,
            raw_description="",
            structured_text="کد: 99999999",
            unique_code="99999999",
            image_file_ids=[],
            image_urls=[],
            llm_used=False,
        )
        db.add(near_price)
        db.add(near_area)
        db.commit()
        widened_price = [item.unique_code for item in match_listings(db, price=(None, 140_000_000_000))]
        self.assertIn("88888888", widened_price)
        widened_area = [item.unique_code for item in match_listings(db, area=(70, 90), bedrooms=2)]
        self.assertIn("99999999", widened_area)
        self.assertNotIn("11111111", widened_area)
        homes = [item.unique_code for item in match_listings(db, category="residential", deal_type="sell")]
        offices = [item.unique_code for item in match_listings(db, category="commercial", deal_type="sell")]
        self.assertIn("11111111", homes)
        self.assertNotIn("10101010", homes)
        self.assertNotIn("12121212", homes)
        self.assertEqual(offices, ["10101010"])
        rented = [
            item.unique_code
            for item in match_listings(
                db,
                deal_type="rent",
                category="residential",
                deposit=(None, 3_000_000_000),
                rent=(None, 150_000_000),
            )
        ]
        self.assertCountEqual(rented, ["12121212", "14141414"])
        zero_rent = [
            item.unique_code
            for item in match_listings(db, deal_type="rent", category="residential", rent=(0, 0))
        ]
        self.assertCountEqual(zero_rent, ["13131313", "14141414"])
        ranged = [
            item.unique_code
            for item in match_listings(
                db,
                deal_type="rent",
                category="residential",
                deposit=(None, 3_000_000_000),
                rent=(None, 200_000_000),
            )
        ]
        self.assertIn("14141414", ranged)
        self.assertIn("12121212", ranged)
        too_low = [
            item.unique_code
            for item in match_listings(
                db,
                deal_type="rent",
                category="residential",
                deposit=(None, 500_000_000),
            )
        ]
        self.assertNotIn("14141414", too_low)
        incompatible = [
            item.unique_code
            for item in match_listings(
                db,
                deal_type="rent",
                category="residential",
                deposit=(None, 1_000_000_000),
                rent=(None, 20_000_000),
            )
        ]
        self.assertNotIn("14141414", incompatible)
        self.assertNotIn("12121212", incompatible)
        convertible_ok = [
            item.unique_code
            for item in match_listings(
                db,
                deal_type="rent",
                category="residential",
                deposit=(None, 7_000_000_000),
                rent=(0, 0),
            )
        ]
        self.assertIn("14141414", convertible_ok)
        db.close()

if __name__ == "__main__":
    unittest.main()
