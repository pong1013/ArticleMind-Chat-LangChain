"""Public ASGI acceptance for OwnChat login and registration policies."""
import hashlib
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "chatbot-server"))
from main import create_app


class RegistrationAcceptance(unittest.TestCase):
    def setUp(self):
        data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(data_dir.cleanup)
        env = patch.dict(os.environ, {
            "OWNCHAT_DATA_DIR": data_dir.name,
            "OWNCHAT_SETUP_CODE": "local-test-code",
            "OWNCHAT_SECURE_COOKIE": "false",
            "OWNCHAT_GOOGLE_CLIENT_ID": "local-test-client.apps.googleusercontent.com",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app()

    def claim_owner(self, client):
        response = client.post("/api/auth/setup", json={
            "setup_code": "local-test-code",
            "email": "owner@example.test",
            "password": "owner-test-password",
        })
        self.assertEqual(response.status_code, 200)

    def change_policy(self, admin, mode, emails=None, domains=None):
        response = admin.post("/api/admin/registration", json={
            "mode": mode, "emails": emails or [], "domains": domains or [],
        })
        self.assertEqual(response.status_code, 200, response.text)

    def google_login(self, visitor, email, subject, domain=None, setup_code=None):
        identity = {"email": email, "sub": subject}
        if domain is not None:
            identity["hd"] = domain
        payload = {"credential": "test-provider-token"}
        if setup_code is not None:
            payload["setup_code"] = setup_code
        with patch("main.verify_google_identity", return_value=identity) as verifier:
            response = visitor.post("/api/auth/google", json=payload)
            verifier.assert_called_once_with(
                "test-provider-token", "local-test-client.apps.googleusercontent.com"
            )
        return response

    def test_google_owner_registration_requires_setup_code_and_persists(self):
        with TestClient(self.app) as visitor, TestClient(self.app) as stranger:
            self.assertEqual(self.google_login(
                visitor, "owner@gmail.com", "owner-google-sub", setup_code="bad"
            ).status_code, 403)
            self.assertFalse(visitor.get("/api/auth/status").json()["initialized"])
            response = self.google_login(
                visitor, "owner@gmail.com", "owner-google-sub", setup_code="local-test-code"
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["role"], "admin")
            self.assertEqual(visitor.get("/api/admin/status").status_code, 200)
            self.assertNotEqual(self.google_login(
                stranger, "stranger@gmail.com", "other-google-sub", setup_code="local-test-code"
            ).status_code, 200)
            self.assertEqual(stranger.get("/api/admin/status").status_code, 401)
        with TestClient(create_app()) as owner:
            response = self.google_login(owner, "owner@gmail.com", "owner-google-sub")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(owner.get("/api/admin/status").status_code, 200)

    def test_closed_policy_blocks_new_google_or_password_accounts_and_keeps_existing_login(self):
        with TestClient(self.app) as admin, TestClient(self.app) as visitor:
            self.claim_owner(admin)
            self.change_policy(admin, "public")
            credentials = {"email": "visitor@example.test", "password": "visitor-test-password"}
            self.assertEqual(visitor.post("/api/auth/register", json=credentials).status_code, 200)
            self.assertEqual(visitor.post("/api/auth/logout").status_code, 200)
            self.change_policy(admin, "closed")
            self.assertEqual(visitor.post("/api/auth/login", json=credentials).status_code, 200)
            self.assertEqual(visitor.post("/api/auth/logout").status_code, 200)
            self.assertEqual(visitor.post("/api/auth/register", json={
                "email": "new@example.test", "password": "new-test-password",
            }).status_code, 403)
            self.assertEqual(self.google_login(visitor, "new@gmail.com", "new-google-sub").status_code, 403)

    def test_restricted_password_signup_rejects_new_accounts_and_allows_existing_login(self):
        with TestClient(self.app) as admin, TestClient(self.app) as visitor:
            self.claim_owner(admin)
            self.change_policy(admin, "public")
            credentials = {"email": "visitor@example.test", "password": "visitor-test-password"}
            self.assertEqual(visitor.post("/api/auth/register", json=credentials).status_code, 200)
            self.assertEqual(visitor.post("/api/auth/logout").status_code, 200)
            self.change_policy(admin, "restricted", emails=["approved@gmail.com"], domains=["company.test"])
            for email in ("approved@gmail.com", "employee@company.test"):
                response = visitor.post("/api/auth/register", json={
                    "email": email, "password": "new-test-password",
                })
                self.assertEqual(response.status_code, 403)
                self.assertFalse(visitor.get("/api/auth/status").json()["authenticated"])
            response = visitor.post("/api/auth/login", json=credentials)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["role"], "user")
            self.assertEqual(visitor.get("/api/admin/status").status_code, 403)

    def test_restricted_google_registration_honors_exact_email_and_hosted_domain(self):
        with TestClient(self.app) as admin, TestClient(self.app) as visitor:
            self.claim_owner(admin)
            self.change_policy(admin, "restricted", emails=["approved@gmail.com"], domains=["company.test"])
            for email, sub, hd in [
                ("approved@gmail.com", "exact-sub", None),
                ("employee@company.test", "domain-sub", "company.test"),
            ]:
                response = self.google_login(visitor, email, sub, hd)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["role"], "user")
                self.assertEqual(visitor.post("/api/auth/logout").status_code, 200)
            for email, sub, hd in [
                ("outside@gmail.com", "not-approved-sub", None),
                ("employee@evilcompany.test", "lookalike-sub", "evilcompany.test"),
                ("employee2@company.test", "unverified-hosted-domain-sub", None),
            ]:
                self.assertEqual(self.google_login(visitor, email, sub, hd).status_code, 403)
                self.assertEqual(visitor.get("/api/admin/status").status_code, 401)

    def test_workspace_domain_uses_hosted_domain_claim_instead_of_email_suffix(self):
        with TestClient(self.app) as admin, TestClient(self.app) as visitor:
            self.claim_owner(admin)
            self.change_policy(admin, "restricted", domains=["gmail.com", "company.test"])
            rejected = self.google_login(visitor, "personal@gmail.com", "personal-sub")
            self.assertEqual(rejected.status_code, 403)
            self.assertFalse(visitor.get("/api/auth/status").json()["authenticated"])
            accepted = self.google_login(
                visitor, "employee@alias.test", "alias-sub", "company.test"
            )
            self.assertEqual(accepted.status_code, 200, accepted.text)
            self.assertEqual(accepted.json()["role"], "user")

    def test_legacy_owner_with_whitespace_keeps_session_and_can_sign_in_after_migration(self):
        # Fixture represents the persisted administrator/session schema of Issue #3.
        data_dir = Path(os.environ["OWNCHAT_DATA_DIR"])
        password = "legacy-owner-password"
        salt = bytes(range(16))
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
        old_token = "legacy-fixture-session"
        with sqlite3.connect(data_dir / "ownchat.sqlite3") as db:
            db.executescript("""
                CREATE TABLE administrator (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    email TEXT UNIQUE NOT NULL,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                );
                CREATE TABLE sessions (
                    token_hash TEXT PRIMARY KEY,
                    expires_at INTEGER NOT NULL
                );
            """)
            db.execute("INSERT INTO administrator VALUES (1, ?, ?, ?)", (" owner@example.test ", salt, digest))
            db.execute("INSERT INTO sessions VALUES (?, ?)", (
                hashlib.sha256(old_token.encode()).hexdigest(), int(time.time()) + 3600,
            ))
        with TestClient(create_app()) as owner:
            owner.cookies.set("ownchat_session", old_token)
            self.assertEqual(owner.get("/api/admin/status").status_code, 200)
            self.assertEqual(owner.post("/api/auth/logout").status_code, 200)
            response = owner.post("/api/auth/login", json={
                "email": "owner@example.test", "password": password,
            })
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["role"], "admin")

    def test_policy_and_google_account_persist_when_application_restarts(self):
        with TestClient(self.app) as owner, TestClient(self.app) as visitor:
            self.claim_owner(owner)
            self.change_policy(owner, "public")
            response = self.google_login(visitor, "original@gmail.com", "stable-google-sub")
            self.assertEqual(response.status_code, 200)
            identity = visitor.get("/api/auth/status").json()["account_id"]
            self.assertIsNotNone(identity)
            self.change_policy(owner, "closed")
        with TestClient(create_app()) as visitor:
            self.assertEqual(visitor.get("/api/auth/status").json()["signup_mode"], "closed")
            response = self.google_login(visitor, "changed@gmail.com", "stable-google-sub")
            self.assertEqual(response.status_code, 200, response.text)
            status = visitor.get("/api/auth/status").json()
            self.assertEqual(status["account_id"], identity)
            self.assertEqual(status["role"], "user")
            self.assertEqual(visitor.get("/api/admin/status").status_code, 403)

    def test_rejected_google_token_never_creates_session_or_account(self):
        with TestClient(self.app) as visitor:
            with patch("main.verify_google_identity", side_effect=ValueError("invalid audience")):
                response = visitor.post("/api/auth/google", json={
                    "credential": "invalid-provider-token", "setup_code": "local-test-code",
                })
            self.assertEqual(response.status_code, 401)
            state = visitor.get("/api/auth/status").json()
            self.assertFalse(state["authenticated"])
            self.assertFalse(state["initialized"])
            self.assertEqual(visitor.get("/api/admin/status").status_code, 401)

    def test_google_email_match_does_not_authenticate_password_administrator(self):
        with TestClient(self.app) as admin, TestClient(self.app) as visitor:
            self.claim_owner(admin)
            self.change_policy(admin, "public")
            response = self.google_login(visitor, "owner@example.test", "other-google-sub")
            self.assertEqual(response.status_code, 409)
            self.assertEqual(visitor.get("/api/admin/status").status_code, 401)

    def test_public_password_registration_grants_user_access_without_admin_role(self):
        with TestClient(self.app) as admin, TestClient(self.app) as visitor:
            self.claim_owner(admin)
            self.change_policy(admin, "public")
            credentials = {"email": "visitor@example.test", "password": "visitor-test-password"}
            response = visitor.post("/api/auth/register", json=credentials)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["role"], "user")
            self.assertEqual(visitor.get("/api/auth/status").json()["role"], "user")
            self.assertEqual(visitor.get("/api/admin/status").status_code, 403)
            self.assertEqual(visitor.get("/api/admin/registration").status_code, 403)
            self.assertEqual(visitor.post("/api/admin/registration", json={
                "mode": "closed", "emails": [], "domains": [],
            }).status_code, 403)
            self.assertEqual(admin.get("/api/admin/status").status_code, 200)
            self.assertEqual(visitor.post("/api/auth/logout").status_code, 200)
            self.assertEqual(visitor.post("/api/auth/login", json=credentials).json()["role"], "user")


if __name__ == "__main__":
    unittest.main()
