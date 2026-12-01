import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base, _initialize_offices, get_db
from app.models import DivarConnection, Listing
from app.routers import admin, auth, offices
from app.services.divar_import import OfficeSync, drop_listings_outside
from app.services.matching import match_listings


class OfficesTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine)
        Base.metadata.create_all(engine)
        with patch.object(settings, "admin_username", "first"), patch.object(settings, "admin_password", "first-test"):
            with engine.begin() as conn:
                _initialize_offices(conn)

        def session():
            with self.sessions() as db:
                yield db

        app = FastAPI()
        for router in (admin.router, auth.router, offices.router):
            app.include_router(router, prefix="/api")
        app.dependency_overrides[get_db] = session
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def login(self, username, password, role):
        response = self.client.post("/api/auth/admin", json={"username": username, "password": password})
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["role"], role)
        return {"Authorization": f"Bearer {result['token']}"}

    def test_two_offices_and_shared_bot(self):
        path = "/api/superadmin/offices"
        data = {"name": "Second office", "username": "second", "password": "second-test"}
        first = self.login("first", "first-test", "admin")
        self.assertEqual(self.client.post(path, json=data, headers=first).status_code, 403)
        with patch.object(settings, "superadmin_password", "test-root"):
            root = self.login(settings.superadmin_username, "test-root", "superadmin")
            self.assertEqual(self.client.post(path, json=data, headers=root).status_code, 201)
            self.assertEqual(self.client.post(path, json=data, headers=root).status_code, 409)
            self.assertEqual(len(self.client.get(path, headers=root).json()), 2)
        second = self.login("second", "second-test", "admin")
        self.assertEqual(self.client.get("/api/auth/me", headers=second).json()["name"], data["name"])
        self.assertEqual(self.client.get(path, headers=second).status_code, 403)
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

    def test_sync_actions_only_affect_the_selected_office(self):
        from app.services.divar_import import office_sync

        jobs = {1: OfficeSync(1), 2: OfficeSync(2)}
        with patch("app.services.divar_import._office_jobs", jobs):
            for job in jobs.values():
                job.status.running = True
            office_sync(1).pause_sync()
            self.assertTrue(office_sync(1).status.paused)
            self.assertFalse(office_sync(2).status.paused)
