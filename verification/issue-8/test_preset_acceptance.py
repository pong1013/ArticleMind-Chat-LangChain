"""HTTP acceptance for versioned, pre-generated visitor questions."""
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


ADMIN = "/api/admin/presets"
KNOWLEDGE = "/api/admin/knowledge"
STATUS = "/api/chat/status"
CACHED = "/api/chat/presets"


class PresetAcceptance(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {
            "OWNCHAT_DATA_DIR": directory.name,
            "OWNCHAT_SETUP_CODE": "preset-acceptance-setup",
            "OWNCHAT_SECURE_COOKIE": "false",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app()
        self.provider = RecordingProvider()
        provider = patch("services.model_service.create_model", side_effect=self.provider.factory)
        provider.start()
        self.addCleanup(provider.stop)

    def claim(self, client):
        response = client.post("/api/auth/setup", json={
            "setup_code": "preset-acceptance-setup",
            "email": "owner@example.test",
            "password": "test-owner-password",
        })
        self.assertEqual(response.status_code, 200, response.text)

    def test_installation_has_three_default_draft_questions(self):
        with TestClient(self.app) as admin:
            self.claim(admin)
            response = admin.get(ADMIN)
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()
            self.assertEqual(len(data["draft"]), 3)
            self.assertEqual(len({item["id"] for item in data["draft"]}), 3)
            self.assertTrue(all(item["question"].strip() for item in data["draft"]))
            self.assertEqual(data["published"], [])
            self.assertIsNone(data["active_version"])


    def access_mode(self, admin, mode, **changes):
        path = "/api/admin/chat-settings"
        data = admin.get(path).json()
        data.update(access_mode=mode, **changes)
        result = admin.post(path, json=data)
        self.assertEqual(result.status_code, 200, result.text)

    def draft(self, admin, *questions):
        result = admin.post(ADMIN, json={"questions": [{"question": q} for q in questions]})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def configure_model(self, admin, suffix="original"):
        for kind in ("chat", "embedding"):
            response = admin.post("/api/admin/models", json={
                "kind": kind, "provider": "custom", "model": f"{kind}-{suffix}",
                "base_url": "https://provider.example.test/v1", "api_key": "private-test-key",
            })
            self.assertEqual(response.status_code, 200, response.text)

    def add_source(self, admin, name="research.txt", text=b"Fixture marker: orchids are purple."):
        response = admin.post(KNOWLEDGE + "/files", files={"file": (name, text)})
        self.assertIn(response.status_code, (200, 201), response.text)

    def setup(self, admin, expected="ready"):
        started = admin.post(KNOWLEDGE + "/setup")
        self.assertEqual(started.status_code, 202, started.text)
        for _ in range(250):
            status = admin.get(KNOWLEDGE + "/setup").json()
            if status["status"] in ("ready", "failed"):
                self.assertEqual(status["status"], expected, status)
                return status
            time.sleep(.02)
        self.fail("Setup did not become terminal")

    def published(self, admin):
        result = admin.get(ADMIN)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def visitor_presets(self, visitor):
        result = visitor.get(STATUS)
        self.assertEqual(result.status_code, 200, result.text)
        data = result.json()
        self.assertIn("presets", data)
        for preset in data["presets"]:
            self.assertNotIn("answer", preset)
            self.assertNotIn("sources", preset)
        return data

    def ask_preset(self, visitor, preset_id):
        return visitor.post(f"{CACHED}/{preset_id}", json={})

    def ready_admin(self, admin, questions=("What is the orchid color?", "Where are the orchids?")):
        self.claim(admin)
        self.access_mode(admin, "limited", daily_user_limit=0, daily_global_limit=0)
        self.draft(admin, *questions)
        self.configure_model(admin)
        self.add_source(admin)
        self.setup(admin)
        return self.published(admin)

    def test_setup_generates_each_answer_and_visitors_consume_without_live_calls_or_quota(self):
        with TestClient(self.app) as admin, TestClient(self.app) as first, TestClient(self.app) as second:
            data = self.ready_admin(admin)
            self.assertEqual([q["question"] for q in data["published"]],
                             ["What is the orchid color?", "Where are the orchids?"])
            for item in data["published"]:
                self.assertEqual(item["answer"], "answer from chat-original")
                self.assertTrue(any(kind == "chat" and item["question"] in text
                                    for kind, _, text in self.provider.calls))
            before = list(self.provider.calls)
            initial = self.visitor_presets(first)
            self.assertFalse(initial["can_ask"])
            self.assertEqual(initial["remaining_user"], 0)
            self.assertEqual(initial["remaining_global"], 0)
            self.assertEqual(len(initial["presets"]), 2)
            self.assertFalse(initial["presets"][0]["consumed"])
            first_id = initial["presets"][0]["id"]
            missing = self.ask_preset(first, 999999)
            self.assertEqual(missing.status_code, 404, missing.text)
            result = self.ask_preset(first, first_id)
            self.assertEqual(result.status_code, 200, result.text)
            answer = result.json()
            self.assertEqual(answer["question"], data["published"][0]["question"])
            self.assertEqual(answer["answer"], data["published"][0]["answer"])
            self.assertEqual(answer["active_version"], data["active_version"])
            self.assertEqual(answer["remaining_global"], 0)
            self.assertEqual(answer["remaining_user"], 0)
            self.assertEqual(self.ask_preset(first, first_id).status_code, 409)
            self.assertTrue(self.visitor_presets(first)["presets"][0]["consumed"])
            self.assertFalse(self.visitor_presets(second)["presets"][0]["consumed"])
            self.assertEqual(self.ask_preset(second, first_id).status_code, 200)
            self.assertEqual(first.post("/api/chat/ask", json={"question": "Free text"}).status_code, 403)
            self.assertEqual(self.provider.calls, before, "Preset read must not invoke any provider")

    def test_cached_read_requires_proper_mode_and_survives_restart(self):
        with TestClient(self.app) as admin, TestClient(self.app) as guest:
            data = self.ready_admin(admin)
            first_id = data["published"][0]["id"]
            self.access_mode(admin, "login")
            before = list(self.provider.calls)
            self.assertEqual(self.visitor_presets(guest)["presets"], [])
            self.assertEqual(self.ask_preset(guest, first_id).status_code, 403)
            self.access_mode(admin, "public")
            self.visitor_presets(guest)
            self.assertEqual(self.ask_preset(guest, first_id).status_code, 200)
            cookie = guest.cookies.get("ownchat_visitor")
            self.assertIsNotNone(cookie)
        with TestClient(create_app(), cookies={"ownchat_visitor": cookie}) as restarted:
            data = self.visitor_presets(restarted)
            self.assertTrue(data["presets"][0]["consumed"])
            self.assertEqual(self.ask_preset(restarted, first_id).status_code, 409)
            self.assertEqual(self.ask_preset(restarted, data["presets"][1]["id"]).status_code, 200)
        self.assertEqual(self.provider.calls, before)

    def test_concurrent_same_identity_cannot_consume_preset_twice(self):
        with TestClient(self.app) as admin, TestClient(self.app) as visitor:
            data = self.ready_admin(admin)
            preset_id = data["published"][0]["id"]
            self.visitor_presets(visitor)
            cookie = visitor.cookies.get("ownchat_visitor")
            before = list(self.provider.calls)
            with TestClient(self.app, cookies={"ownchat_visitor": cookie}) as duplicate:
                gate = threading.Barrier(2)
                outcomes = []
                def request(client):
                    gate.wait(timeout=5)
                    outcomes.append(self.ask_preset(client, preset_id).status_code)
                threads = [threading.Thread(target=request, args=(client,)) for client in (visitor, duplicate)]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(timeout=10)
                    self.assertFalse(thread.is_alive())
                self.assertEqual(sorted(outcomes), [200, 409])
                self.assertEqual(self.provider.calls, before)

    def test_admin_permissions_and_manual_edit_without_provider_calls(self):
        with TestClient(self.app) as admin, TestClient(self.app) as guest:
            data = self.ready_admin(admin)
            first_id = data["published"][0]["id"]
            update = {"answer": "Admin supplied the correct orchid fact.", "active_version": data["active_version"]}
            before = list(self.provider.calls)
            self.assertEqual(guest.get(ADMIN).status_code, 401)
            self.assertEqual(guest.post(ADMIN, json={"questions": []}).status_code, 401)
            self.assertEqual(guest.post(f"{ADMIN}/{first_id}/answer", json=update).status_code, 401)
            registration = admin.post("/api/admin/registration", json={"mode": "public", "emails": [], "domains": []})
            self.assertEqual(registration.status_code, 200, registration.text)
            signed_in = guest.post("/api/auth/register", json={
                "email": "member@example.test", "password": "guest-test-password",
            })
            self.assertEqual(signed_in.status_code, 200, signed_in.text)
            self.assertEqual(guest.get(ADMIN).status_code, 403)
            self.assertEqual(guest.post(f"{ADMIN}/{first_id}/answer", json=update).status_code, 403)
            invalid_origin = admin.post(f"{ADMIN}/{first_id}/answer", json=update, headers={"Origin": "https://evil.example.test"})
            self.assertEqual(invalid_origin.status_code, 403, invalid_origin.text)
            invalid_version = dict(update, active_version=data["active_version"] + 100)
            self.assertEqual(admin.post(f"{ADMIN}/{first_id}/answer", json=invalid_version).status_code, 409)
            saved = admin.post(f"{ADMIN}/{first_id}/answer", json=update)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(self.published(admin)["published"][0]["answer"], update["answer"])
            self.access_mode(admin, "limited", show_sources=False)
            received = self.ask_preset(guest, first_id)
            self.assertEqual(received.status_code, 200, received.text)
            self.assertEqual(received.json()["answer"], update["answer"])
            self.assertEqual(received.json()["sources"], [])
            self.assertEqual(self.provider.calls, before)

    def test_draft_change_and_failed_generation_preserve_previous_published_cache(self):
        with TestClient(self.app) as admin, TestClient(self.app) as guest:
            old = self.ready_admin(admin)
            old_id = old["published"][0]["id"]
            self.draft(admin, "New question marker?")
            self.configure_model(admin, "new")
            self.add_source(admin, "new.txt", b"Updated source fixture.")
            self.assertEqual(self.published(admin)["published"], old["published"])
            self.provider.fail_question = "New question marker?"
            failed = self.setup(admin, "failed")
            self.assertEqual(failed["active_version"], old["active_version"])
            self.assertNotIn("private-test-key", str(failed))
            self.assertEqual(self.published(admin)["published"], old["published"])
            posted = self.ask_preset(guest, old_id)
            self.assertEqual(posted.status_code, 200, posted.text)
            self.assertEqual(posted.json()["answer"], old["published"][0]["answer"])
            self.provider.fail_question = None
            ready = self.setup(admin)
            self.assertNotEqual(ready["active_version"], old["active_version"])
            new = self.published(admin)
            self.assertEqual([item["question"] for item in new["published"]], ["New question marker?"])
            self.assertEqual(new["published"][0]["answer"], "answer from chat-new")
            self.assertEqual(self.ask_preset(guest, old_id).status_code, 404)
            answer = self.ask_preset(guest, new["published"][0]["id"])
            self.assertEqual(answer.status_code, 200, answer.text)
            self.assertEqual(answer.json()["answer"], "answer from chat-new")


    def test_unchanged_question_id_regenerates_answer_for_new_knowledge_version(self):
        with TestClient(self.app) as admin, TestClient(self.app) as guest:
            old = self.ready_admin(admin)
            old_id = old["published"][0]["id"]
            self.assertEqual(self.ask_preset(guest, old_id).status_code, 200)
            draft = admin.post(ADMIN, json={"questions": old["draft"]})
            self.assertEqual(draft.status_code, 200, draft.text)
            self.assertEqual([q["id"] for q in draft.json()["draft"]], [q["id"] for q in old["draft"]])
            self.configure_model(admin, "updated")
            self.add_source(admin, "more.txt", b"Updated orchid research.")
            self.setup(admin)
            active = self.published(admin)
            self.assertEqual(active["published"][0]["id"], old_id)
            self.assertNotEqual(active["active_version"], old["active_version"])
            self.assertEqual(active["published"][0]["answer"], "answer from chat-updated")
            self.assertFalse(self.visitor_presets(guest)["presets"][0]["consumed"])
            before = list(self.provider.calls)
            self.assertEqual(self.ask_preset(guest, old_id).json()["answer"], "answer from chat-updated")
            self.assertEqual(self.provider.calls, before)

    def test_invalid_and_duplicate_draft_questions_do_not_replace_existing_draft(self):
        with TestClient(self.app) as admin:
            self.claim(admin)
            original = self.published(admin)["draft"]
            for questions in (
                [{"question": "   "}],
                [{"question": "Duplicate?"}, {"question": "Duplicate?"}],
                [{"id": 9999999, "question": "Unknown ID?"}],
                [original[0], original[0]],
                [{"question": f"Question {n}"} for n in range(21)],
            ):
                with self.subTest(questions=questions):
                    result = admin.post(ADMIN, json={"questions": questions})
                    self.assertEqual(result.status_code, 422, result.text)
                    self.assertEqual(self.published(admin)["draft"], original)

    def test_invalid_preset_ids_do_not_edit_or_consume_published_answer(self):
        with TestClient(self.app, raise_server_exceptions=False) as admin, \
                TestClient(self.app, raise_server_exceptions=False) as visitor:
            published = self.ready_admin(admin)
            preset = published["published"][0]
            before_calls = list(self.provider.calls)
            update = {"answer": "Must not be saved", "active_version": published["active_version"]}
            self.visitor_presets(visitor)

            for invalid_id in (9223372036854775808, 0, -1, "invalid"):
                with self.subTest(route="visitor", preset_id=invalid_id):
                    response = self.ask_preset(visitor, invalid_id)
                    self.assertEqual(response.status_code, 422, response.text)
                with self.subTest(route="administrator", preset_id=invalid_id):
                    response = admin.post(f"{ADMIN}/{invalid_id}/answer", json=update)
                    self.assertEqual(response.status_code, 422, response.text)

            self.assertEqual(self.published(admin), published)
            self.assertFalse(self.visitor_presets(visitor)["presets"][0]["consumed"])
            received = self.ask_preset(visitor, preset["id"])
            self.assertEqual(received.status_code, 200, received.text)
            self.assertEqual(received.json()["answer"], preset["answer"])
            self.assertEqual(self.provider.calls, before_calls)

    def test_unready_cannot_consume_cache(self):
        with TestClient(self.app) as admin, TestClient(self.app) as guest:
            self.claim(admin)
            self.access_mode(admin, "limited")
            self.assertEqual(self.visitor_presets(guest)["presets"], [])
            self.assertEqual(self.ask_preset(guest, 1).status_code, 503)
            self.assertEqual(self.provider.calls, [])


class RecordingProvider:
    """Controlled provider seam that records both chat and embedding work."""
    def __init__(self):
        self.calls = []
        self.fail_question = None

    def factory(self, kind, config):
        owner = self

        class SDK:
            def embed_documents(self, texts):
                owner.calls.append(("documents", config.model, list(texts)))
                return [[1.0, 0.0] for _ in texts]

            def embed_query(self, text):
                owner.calls.append(("query", config.model, text))
                return [1.0, 0.0]

            def invoke(self, messages):
                text = repr(messages)
                owner.calls.append(("chat", config.model, text))
                if owner.fail_question and owner.fail_question in text:
                    raise RuntimeError("test provider failed for private-test-key")
                return SimpleNamespace(content=f"answer from {config.model}")

        return SDK()
