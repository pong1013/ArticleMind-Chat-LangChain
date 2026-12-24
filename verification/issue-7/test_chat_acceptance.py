"""Independent HTTP acceptance for the personalized AI chat and daily quotas."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "chatbot-server"))
from main import create_app


SETTINGS = "/api/admin/chat-settings"
STATUS = "/api/chat/status"
ASK = "/api/chat/ask"
KNOWLEDGE = "/api/admin/knowledge"


class ChatAcceptance(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {
            "OWNCHAT_DATA_DIR": directory.name,
            "OWNCHAT_SETUP_CODE": "initial-owner-test-code",
            "OWNCHAT_SECURE_COOKIE": "false",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app()

    def claim(self, client):
        response = client.post("/api/auth/setup", json={
            "setup_code": "initial-owner-test-code",
            "email": "owner@example.test",
            "password": "test-owner-password",
        })
        self.assertEqual(response.status_code, 200, response.text)

    def test_chat_is_not_ready_before_a_knowledge_base_is_published(self):
        with TestClient(self.app) as guest:
            status = guest.get(STATUS)
            self.assertEqual(status.status_code, 200, status.text)
            self.assertFalse(status.json()["ready"])
            self.assertFalse(status.json()["can_ask"])
            response = guest.post(ASK, json={"question": "What is known?"})
            self.assertEqual(response.status_code, 503, response.text)

    def configure(self, client, **changes):
        settings = client.get(SETTINGS)
        self.assertEqual(settings.status_code, 200, settings.text)
        payload = settings.json()
        payload.update(changes)
        response = client.post(SETTINGS, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def signup(self, admin, client, email):
        registration = admin.post("/api/admin/registration", json={"mode": "public", "emails": [], "domains": []})
        self.assertEqual(registration.status_code, 200, registration.text)
        result = client.post("/api/auth/register", json={"email": email, "password": "guest-test-password"})
        self.assertEqual(result.status_code, 200, result.text)

    def setup_knowledge(self, admin, suffix="original"):
        for kind in ("chat", "embedding"):
            response = admin.post("/api/admin/models", json={
                "kind": kind, "provider": "custom", "model": f"{kind}-{suffix}",
                "base_url": "https://provider.example.test/v1", "api_key": "private-test-key",
            })
            self.assertEqual(response.status_code, 200, response.text)
        uploaded = admin.post(KNOWLEDGE + "/files", files={
            "file": ("research.txt", b"Unique source marker: the greenhouse contains five orchids.")
        })
        self.assertIn(uploaded.status_code, (200, 201), uploaded.text)
        started = admin.post(KNOWLEDGE + "/setup")
        self.assertEqual(started.status_code, 202, started.text)
        for _ in range(200):
            status = admin.get(KNOWLEDGE + "/setup").json()
            if status["status"] == "ready":
                return
            if status["status"] == "failed":
                self.fail(str(status))
            time.sleep(.02)
        self.fail("Setup did not become ready")

    def ready_visitor(self, client):
        result = client.get(STATUS)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["ready"])
        return result.json()

    def test_settings_are_private_except_public_presentation_and_survive_restart(self):
        with TestClient(self.app) as admin, TestClient(self.app) as guest:
            self.claim(admin)
            self.assertEqual(guest.get(SETTINGS).status_code, 401)
            self.assertEqual(guest.post(SETTINGS, json={}).status_code, 401)
            self.signup(admin, guest, "member@example.test")
            self.assertEqual(guest.get(SETTINGS).status_code, 403)
            saved = self.configure(admin, name="Orchid Assistant", avatar="",
                                   description="Greenhouse reference", welcome="Ask about plants",
                                   system_prompt="Private owner instruction marker",
                                   language="Traditional Chinese", tone="friendly",
                                   show_sources=False, answer_mode="mixed",
                                   access_mode="public", daily_user_limit=3, daily_global_limit=6)
            self.assertEqual(saved["system_prompt"], "Private owner instruction marker")
            self.assertEqual(guest.post(SETTINGS, json=saved).status_code, 403)
            self.assertEqual(admin.post(SETTINGS, json=saved, headers={"Origin": "https://evil.example.test"}).status_code, 403)
            invalid = dict(saved, daily_user_limit=-1)
            self.assertEqual(admin.post(SETTINGS, json=invalid).status_code, 422)
            invalid = dict(saved, avatar="data:text/html;base64,PGgxPkJhZDwvaDE+")
            self.assertEqual(admin.post(SETTINGS, json=invalid).status_code, 422)
            invalid = dict(saved, access_mode="unknown")
            self.assertEqual(admin.post(SETTINGS, json=invalid).status_code, 422)
            status = guest.get(STATUS)
            self.assertEqual(status.status_code, 200, status.text)
            data = status.json()
            self.assertEqual(data["name"], "Orchid Assistant")
            self.assertEqual(data["description"], "Greenhouse reference")
            self.assertEqual(data["welcome"], "Ask about plants")
            self.assertNotIn("Private owner instruction marker", status.text)
            self.assertNotIn("system_prompt", data)
            session = admin.cookies.get("ownchat_session")
        with TestClient(create_app(), cookies={"ownchat_session": session}) as restarted:
            persisted = restarted.get(SETTINGS)
            self.assertEqual(persisted.status_code, 200, persisted.text)
            self.assertEqual(persisted.json()["daily_global_limit"], 6)
            self.assertEqual(persisted.json()["name"], "Orchid Assistant")

    def test_login_and_limited_modes_reject_nonmembers_before_provider_call(self):
        provider = RecordingProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory), \
                TestClient(self.app) as admin, TestClient(self.app) as guest:
            self.claim(admin)
            self.setup_knowledge(admin)
            provider.clear()
            self.configure(admin, access_mode="login", daily_user_limit=3, daily_global_limit=4)
            state = self.ready_visitor(guest)
            self.assertFalse(state["can_ask"])
            self.assertEqual(guest.post(ASK, json={"question": "blocked"}).status_code, 403)
            self.configure(admin, access_mode="limited")
            self.assertFalse(self.ready_visitor(guest)["can_ask"])
            self.assertEqual(guest.post(ASK, json={"question": "another blocked"}).status_code, 403)
            self.assertEqual(provider.call_count, 0)
            self.signup(admin, guest, "signed-in@example.test")
            self.assertTrue(self.ready_visitor(guest)["can_ask"])
            admitted = guest.post(ASK, json={"question": "How many orchids?"})
            self.assertEqual(admitted.status_code, 200, admitted.text)
            self.assertEqual(provider.call_count, 1)

    def test_public_chat_session_isolation_and_live_site_quota(self):
        provider = RecordingProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory), \
                TestClient(self.app) as admin, TestClient(self.app) as one, TestClient(self.app) as two:
            self.claim(admin)
            self.setup_knowledge(admin)
            self.configure(admin, access_mode="public", daily_user_limit=2, daily_global_limit=3)
            provider.clear()
            self.assertTrue(self.ready_visitor(one)["can_ask"])
            self.assertTrue(self.ready_visitor(two)["can_ask"])
            self.assertTrue(one.cookies.get("ownchat_visitor"))
            self.assertNotEqual(one.cookies.get("ownchat_visitor"), two.cookies.get("ownchat_visitor"))
            first = one.post(ASK, json={"question": "private first guest marker"})
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json()["remaining_user"], 1)
            self.assertEqual(first.json()["remaining_global"], 2)
            second = one.post(ASK, json={"question": "follow-up first guest"})
            self.assertEqual(second.status_code, 200, second.text)
            self.assertIn("private first guest marker", provider.chat_calls[-1][1])
            denied = one.post(ASK, json={"question": "over individual quota"})
            self.assertEqual(denied.status_code, 429)
            other = two.post(ASK, json={"question": "other independent visitor"})
            self.assertEqual(other.status_code, 200, other.text)
            self.assertNotIn("private first guest marker", provider.chat_calls[-1][1])
            self.assertEqual(other.json()["remaining_global"], 0)
            self.assertEqual(two.post(ASK, json={"question": "over site quota"}).status_code, 429)
            self.assertEqual(provider.call_count, 3)

    def test_authenticated_quota_follows_account_between_sessions_and_day_reset(self):
        provider = RecordingProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory), \
                patch("services.chat_service.utc_day", return_value="2028-04-01") as clock, \
                TestClient(self.app) as admin, TestClient(self.app) as member:
            self.claim(admin)
            self.setup_knowledge(admin)
            self.configure(admin, access_mode="login", daily_user_limit=1, daily_global_limit=2)
            self.signup(admin, member, "persistent@example.test")
            provider.clear()
            first = member.post(ASK, json={"question": "first authenticated question"})
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json()["remaining_user"], 0)
            with TestClient(create_app()) as restarted:
                login = restarted.post("/api/auth/login", json={
                    "email": "persistent@example.test", "password": "guest-test-password"
                })
                self.assertEqual(login.status_code, 200, login.text)
                self.assertEqual(self.ready_visitor(restarted)["remaining_user"], 0)
                self.assertEqual(restarted.post(ASK, json={"question": "same account another session"}).status_code, 429)
                clock.return_value = "2028-04-02"
                status = self.ready_visitor(restarted)
                self.assertEqual(status["remaining_user"], 1)
                self.assertEqual(status["remaining_global"], 2)
                fresh = restarted.post(ASK, json={"question": "new UTC day"})
                self.assertEqual(fresh.status_code, 200, fresh.text)
                self.assertEqual(fresh.json()["remaining_user"], 0)
            self.assertEqual(provider.call_count, 2)

    def test_failed_provider_call_consumes_admitted_attempt_but_invalid_request_does_not(self):
        provider = RecordingProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory), \
                TestClient(self.app) as admin, TestClient(self.app) as guest:
            self.claim(admin)
            self.setup_knowledge(admin)
            self.configure(admin, access_mode="public", daily_user_limit=1, daily_global_limit=2)
            provider.clear()
            initial = self.ready_visitor(guest)
            self.assertEqual(initial["remaining_user"], 1)
            invalid = guest.post(ASK, json={"question": ""})
            self.assertEqual(invalid.status_code, 422)
            self.assertEqual(provider.call_count, 0)
            self.assertEqual(self.ready_visitor(guest)["remaining_user"], 1)
            provider.fail = True
            failure = guest.post(ASK, json={"question": "provider will fail"})
            self.assertEqual(failure.status_code, 502, failure.text)
            self.assertNotIn("private-test-key", failure.text)
            self.assertEqual(self.ready_visitor(guest)["remaining_user"], 0)
            self.assertEqual(guest.post(ASK, json={"question": "retry denied"}).status_code, 429)
            self.assertEqual(provider.call_count, 1)

    def test_concurrent_admission_reserves_global_quota_atomically(self):
        provider = RecordingProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory), \
                TestClient(self.app) as admin, TestClient(self.app) as one, TestClient(self.app) as two:
            self.claim(admin)
            self.setup_knowledge(admin)
            self.configure(admin, access_mode="public", daily_user_limit=10, daily_global_limit=1)
            provider.clear()
            self.ready_visitor(one)
            self.ready_visitor(two)
            provider.block = True
            results = []
            def ask(client):
                results.append(client.post(ASK, json={"question": "concurrent request"}))
            admitted_thread = threading.Thread(target=ask, args=(one,))
            admitted_thread.start()
            try:
                self.assertTrue(provider.started.wait(5), "First request never reached provider")
                denied = two.post(ASK, json={"question": "concurrent competing request"})
                self.assertEqual(denied.status_code, 429, denied.text)
                self.assertEqual(provider.call_count, 1)
            finally:
                provider.release.set()
                admitted_thread.join(timeout=10)
            self.assertFalse(admitted_thread.is_alive())
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].status_code, 200, results[0].text)

    def test_personalization_and_answer_mode_use_pinned_models_and_source_visibility(self):
        provider = RecordingProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory), \
                TestClient(self.app) as admin, TestClient(self.app) as guest:
            self.claim(admin)
            self.setup_knowledge(admin)
            self.configure(admin, access_mode="public", system_prompt="OwnerPersonaMarker",
                           language="Traditional Chinese", tone="warm",
                           show_sources=True, answer_mode="knowledge-only")
            provider.clear()
            first = guest.post(ASK, json={"question": "What is in the greenhouse?"})
            self.assertEqual(first.status_code, 200, first.text)
            self.assertIn("research.txt", first.json()["sources"])
            model, prompt = provider.chat_calls[-1]
            self.assertEqual(model, "chat-original")
            for marker in ("OwnerPersonaMarker", "Traditional Chinese", "warm", "Unique source marker"):
                self.assertIn(marker, prompt)
            self.assertRegex(prompt.lower(), r"(only|solely|do not invent|if .{0,40}(missing|not contain))")
            # Draft model settings should not supersede the active published pair until setup succeeds.
            changed = admin.post("/api/admin/models", json={
                "kind": "chat", "provider": "custom", "model": "unpublished-chat",
                "base_url": "https://provider.example.test/v1", "api_key": "draft-secret",
            })
            self.assertEqual(changed.status_code, 200, changed.text)
            self.configure(admin, answer_mode="mixed", show_sources=False)
            second = guest.post(ASK, json={"question": "What else can you tell me?"})
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual(second.json()["sources"], [])
            model, mixed_prompt = provider.chat_calls[-1]
            self.assertEqual(model, "chat-original")
            self.assertIn("embedding-original", provider.embedding_models)
            self.assertNotEqual(prompt, mixed_prompt)
            self.assertRegex(mixed_prompt.lower(), r"(general|outside|own knowledge)")


    def test_tampered_guest_cookie_cannot_recover_another_visitors_history(self):
        provider = RecordingProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory), \
                TestClient(self.app) as admin, TestClient(self.app) as one:
            self.claim(admin)
            self.setup_knowledge(admin)
            self.configure(admin, access_mode="public", daily_user_limit=5, daily_global_limit=10)
            provider.clear()
            self.ready_visitor(one)
            first = one.post(ASK, json={"question": "private history marker"})
            self.assertEqual(first.status_code, 200, first.text)
            token = one.cookies.get("ownchat_visitor")
            tampered = token[:-1] + ("0" if token[-1] != "0" else "1")
            with TestClient(self.app, cookies={"ownchat_visitor": tampered}) as forged:
                response = forged.get(STATUS)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertNotIn("private history marker", response.text)
                self.assertIn("ownchat_visitor=", response.headers.get("set-cookie", ""))
                answer = forged.post(ASK, json={"question": "untrusted guest"})
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertNotIn("private history marker", provider.chat_calls[-1][1])
            self.assertEqual(one.post(ASK, json={"question": "cross-origin"},
                                      headers={"Origin": "https://attacker.example.test"}).status_code, 403)
            self.assertEqual(provider.call_count, 2)

    def test_concurrent_requests_from_same_account_cannot_bypass_individual_quota(self):
        provider = RecordingProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory), \
                TestClient(self.app) as admin, TestClient(self.app) as member:
            self.claim(admin)
            self.setup_knowledge(admin)
            self.configure(admin, access_mode="public", daily_user_limit=1, daily_global_limit=10)
            self.signup(admin, member, "concurrent@example.test")
            provider.clear()
            with TestClient(self.app, cookies={"ownchat_session": member.cookies.get("ownchat_session")}) as second:
                provider.block = True
                results = []
                first = threading.Thread(target=lambda: results.append(member.post(ASK, json={"question": "first ask"})))
                first.start()
                try:
                    self.assertTrue(provider.started.wait(5), "First request never reached provider")
                    denial = second.post(ASK, json={"question": "same identity second ask"})
                    self.assertEqual(denial.status_code, 429, denial.text)
                    self.assertEqual(provider.call_count, 1)
                finally:
                    provider.release.set()
                    first.join(timeout=10)
                self.assertFalse(first.is_alive())
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0].status_code, 200, results[0].text)


class RecordingProvider:
    """Provider boundary fake; model setup/query use actual app code and persistence."""
    def __init__(self):
        self.chat_calls = []
        self.embedding_models = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.block = False
        self.fail = False

    @property
    def call_count(self):
        return len(self.chat_calls)

    def clear(self):
        self.chat_calls.clear()
        self.embedding_models.clear()

    def factory(self, kind, config):
        provider = self

        class SDK:
            def embed_documents(self, texts):
                provider.embedding_models.append(config.model)
                return [[1.0, 0.0] for _ in texts]

            def embed_query(self, text):
                provider.embedding_models.append(config.model)
                return [1.0, 0.0]

            def invoke(self, messages):
                provider.chat_calls.append((config.model, repr(messages)))
                if provider.block:
                    provider.started.set()
                    if not provider.release.wait(8):
                        raise RuntimeError("test provider timeout")
                if provider.fail:
                    raise RuntimeError("provider refused private-test-key")
                return SimpleNamespace(content=f"answer from {config.model}")

        return SDK()
