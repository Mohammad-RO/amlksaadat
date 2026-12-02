import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base, _migrate_agent_memberships, _replace_sqlite_table
from app.models import Agent, AgentLoginChallenge, Listing, Office
from app.deps import require_agent
from app.security import create_token, decode_token
from app.services.login_otp import _code_digest, verify_login_otp


class AgentMembershipMigrationTest(unittest.TestCase):
    phone = "09120000999"
    challenge_id = "a" * 32

    def legacy_database(self, indexed=True):
        engine = create_engine("sqlite://", poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE agent_login_challenges")
            connection.exec_driver_sql("DROP TABLE agents")
            unique = "" if indexed else "UNIQUE"
            connection.exec_driver_sql(f"""
                CREATE TABLE agents (
                    office_id INTEGER NOT NULL REFERENCES offices(id),
                    id INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL,
                    phone VARCHAR(11) NOT NULL {unique}, is_active BOOLEAN NOT NULL,
                    created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL
                )
            """)
            if indexed:
                connection.exec_driver_sql("CREATE UNIQUE INDEX ix_agents_phone ON agents(phone)")
            connection.exec_driver_sql("CREATE INDEX ix_agents_office_id ON agents(office_id)")
            connection.exec_driver_sql("""
                CREATE TABLE agent_login_challenges (
                    agent_id INTEGER PRIMARY KEY REFERENCES agents(id) ON DELETE CASCADE,
                    phone VARCHAR(11) NOT NULL, challenge_id VARCHAR(32) NOT NULL,
                    code_digest VARCHAR(64) NOT NULL, expires_at BIGINT NOT NULL,
                    attempts_left INTEGER NOT NULL
                )
            """)
        with Session(engine) as db, db.begin():
            db.add_all([Office(id=1, name="First"), Office(id=2, name="Second")])
            db.flush()
            db.add(Agent(id=7, office_id=1, name="Legacy", phone=self.phone))
            db.flush()
            db.add(Listing(id=71, office_id=1, agent_id=7, divar_token="old-token", divar_url="test",
                           title="Legacy listing", unique_code="12345678", image_file_ids=["archived-photo"]))
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO agent_login_challenges VALUES (?, ?, ?, ?, ?, ?)",
                (7, self.phone, self.challenge_id,
                 _code_digest("agent", "7", self.phone, self.challenge_id, "12345"), 2_000_000_000, 5),
            )
        with engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()
        return engine

    def test_existing_rows_sessions_and_pending_codes_survive_idempotent_migration(self):
        for indexed in (True, False):
            with self.subTest(indexed=indexed):
                engine = self.legacy_database(indexed)
                existing_token = create_token("7", "agent", "Legacy", verified_phone=self.phone)
                for _ in range(2):
                    _migrate_agent_memberships(engine)
                with engine.connect() as connection:
                    self.assertEqual(connection.exec_driver_sql("PRAGMA foreign_keys").scalar(), 1)
                    self.assertEqual(connection.exec_driver_sql("PRAGMA foreign_key_check").all(), [])
                    foreign_key = next(item for item in inspect(connection).get_foreign_keys("listings")
                                       if item["constrained_columns"] == ["agent_id"])
                    self.assertEqual(foreign_key["referred_table"], "agents")
                with Session(engine) as db:
                    self.assertEqual(db.get(Agent, 7).name, "Legacy")
                    self.assertEqual(require_agent(decode_token(existing_token), db).id, 7)
                    listing = db.get(Listing, 71)
                    self.assertEqual((listing.agent_id, listing.office_id, listing.image_file_ids), (7, 1, ["archived-photo"]))
                    self.assertEqual(db.get(AgentLoginChallenge, self.phone).subject, "7")
                    db.add(Agent(office_id=2, name="Second membership", phone=self.phone))
                    db.commit()
                    db.add(Agent(office_id=1, name="Duplicate", phone=self.phone))
                    with self.assertRaises(IntegrityError):
                        db.commit()
                    db.rollback()
                    with patch("app.services.login_otp.time", return_value=1_900_000_000):
                        self.assertEqual(verify_login_otp(db, "agent", self.phone, self.challenge_id, "12345"), self.phone)
                        self.assertIsNone(verify_login_otp(db, "agent", self.phone, self.challenge_id, "12345"))

    def test_partial_failure_rolls_back_table_replacement(self):
        engine = self.legacy_database()

        def fail_after_replacement(connection, table, expressions=None):
            _replace_sqlite_table(connection, table, expressions)
            if table.name == "agent_login_challenges":
                raise RuntimeError("Simulated migration failure")

        with patch("app.database._replace_sqlite_table", side_effect=fail_after_replacement):
            with self.assertRaisesRegex(RuntimeError, "Simulated"):
                _migrate_agent_memberships(engine)
        with engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("PRAGMA foreign_keys").scalar(), 1)
            self.assertIn("agent_id", {item["name"] for item in inspect(connection).get_columns("agent_login_challenges")})
            self.assertEqual(connection.exec_driver_sql("SELECT agent_id FROM listings WHERE id=71").scalar(), 7)
            self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM agent_login_challenges").scalar(), 1)
            self.assertEqual(connection.exec_driver_sql("PRAGMA foreign_key_check").all(), [])
        _migrate_agent_memberships(engine)
