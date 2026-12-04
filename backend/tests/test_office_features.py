import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import _migrate_office_features
from app.models import Office


class OfficeFeaturesMigrationTest(unittest.TestCase):
    def test_existing_offices_keep_access_and_new_offices_default_to_disabled(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            connection.exec_driver_sql("""
                CREATE TABLE offices (
                    id INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL,
                    username VARCHAR(120) UNIQUE, password_hash TEXT
                )
            """)
            connection.exec_driver_sql("INSERT INTO offices VALUES (7, 'Existing office', 'legacy', '')")
            _migrate_office_features(connection)
        with Session(engine) as db, db.begin():
            office = db.get(Office, 7)
            self.assertTrue(office.description_template_enabled)
            self.assertEqual(office.name, "Existing office")
            office.description_template_enabled = False
            db.add(Office(id=8, name="New office"))
        with engine.begin() as connection:
            _migrate_office_features(connection)
            connection.exec_driver_sql("INSERT INTO offices (id, name) VALUES (9, 'New raw office')")
            rows = connection.exec_driver_sql(
                "SELECT id, description_template_enabled FROM offices ORDER BY id"
            ).all()
            self.assertEqual(rows, [(7, 0), (8, 0), (9, 0)])
