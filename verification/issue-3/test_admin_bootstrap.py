"""HTTP acceptance for fresh deployment and the administrator setup boundary.

Run from the repository root with:
    python -m unittest discover -s verification/issue-3 -p 'test_*.py'
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "chatbot-server"))

from fastapi.testclient import TestClient


class AdminBootstrapAcceptance(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.environment = patch.dict(
            os.environ,
            {
                "OWNCHAT_DATA_DIR": self.temp_dir.name,
                "OWNCHAT_SETUP_CODE": "local-test-code-only",
                "OWNCHAT_SECURE_COOKIE": "false",
            },
            clear=True,
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        from main import create_app

        self.create_app = create_app

    def test_unconfigured_app_starts_without_model_or_external_database(self):
        with TestClient(self.create_app()) as client:
            response = client.get("/api/auth/status")
            self.assertEqual(response.status_code, 200)
            status = response.json()
            self.assertFalse(status["initialized"])
            self.assertFalse(status["authenticated"])
            self.assertIsNone(status["role"])
            self.assertEqual(client.get("/api/admin/status").status_code, 401)

    @staticmethod
    def setup_payload(email="owner@example.test", code="local-test-code-only"):
        return {"setup_code": code, "email": email, "password": "test-owner-password"}

    def test_wrong_code_cannot_claim_first_administrator(self):
        with TestClient(self.create_app()) as client:
            response = client.post("/api/auth/setup", json=self.setup_payload(code="wrong-code"))
            self.assertEqual(response.status_code, 403)
            self.assertFalse(client.get("/api/auth/status").json()["initialized"])
            self.assertEqual(client.get("/api/admin/status").status_code, 401)

    def test_successful_claim_grants_admin_session_and_rejects_second_claim(self):
        with TestClient(self.create_app()) as owner, TestClient(self.create_app()) as stranger:
            response = owner.post("/api/auth/setup", json=self.setup_payload())
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["role"], "admin")
            cookie = response.headers["set-cookie"].lower()
            self.assertIn("httponly", cookie)
            self.assertIn("samesite=strict", cookie)
            self.assertEqual(owner.get("/api/admin/status").status_code, 200)
            self.assertEqual(stranger.get("/api/admin/status").status_code, 401)
            self.assertEqual(stranger.post(
                "/api/auth/setup", json=self.setup_payload(email="stranger@example.test")
            ).status_code, 409)
            self.assertEqual(stranger.get("/api/admin/status").status_code, 401)

    def test_concurrent_attempts_can_claim_only_one_administrator(self):
        barrier = Barrier(2)

        def claim(email):
            with TestClient(self.create_app()) as client:
                barrier.wait(timeout=10)
                response = client.post("/api/auth/setup", json=self.setup_payload(email))
                return response.status_code, client.get("/api/admin/status").status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, ["first@example.test", "second@example.test"]))
        self.assertCountEqual(results, [(200, 200), (409, 401)])

    def test_owner_account_survives_new_app_instance_and_logout_revokes_session(self):
        with TestClient(self.create_app()) as client:
            self.assertEqual(client.post("/api/auth/setup", json=self.setup_payload()).status_code, 200)

        with TestClient(self.create_app()) as client:
            state = client.get("/api/auth/status").json()
            self.assertTrue(state["initialized"])
            self.assertFalse(state["authenticated"])
            self.assertEqual(client.post("/api/auth/login", json={
                "email": "owner@example.test", "password": "wrong-password"
            }).status_code, 401)
            self.assertEqual(client.post("/api/auth/login", json={
                "email": "owner@example.test", "password": "test-owner-password"
            }).status_code, 200)
            self.assertEqual(client.get("/api/admin/status").status_code, 200)

            issued_cookie = client.cookies.get("ownchat_session")
            self.assertTrue(issued_cookie)
            self.assertEqual(client.post("/api/auth/logout").status_code, 200)
            self.assertEqual(client.get("/api/admin/status").status_code, 401)
            client.cookies.set("ownchat_session", issued_cookie)
            self.assertEqual(client.get("/api/admin/status").status_code, 401)


if __name__ == "__main__":
    unittest.main()
