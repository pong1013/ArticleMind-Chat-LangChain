"""Acceptance coverage for OwnChat's administrator-facing model configuration."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "chatbot-server"))
from main import create_app


class ModelConfigurationAcceptance(unittest.TestCase):
    def setUp(self):
        data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(data_dir.cleanup)
        env = patch.dict(os.environ, {
            "OWNCHAT_DATA_DIR": data_dir.name,
            "OWNCHAT_SETUP_CODE": "test-model-setup-code",
            "OWNCHAT_SECURE_COOKIE": "false",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app()

    def owner(self, admin):
        response = admin.post("/api/auth/setup", json={
            "setup_code": "test-model-setup-code",
            "email": "owner@example.test",
            "password": "owner-test-password",
        })
        self.assertEqual(response.status_code, 200)

    def test_admin_can_read_unconfigured_models_and_catalog(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            response = admin.get("/api/admin/models")
            self.assertEqual(response.status_code, 200, response.text)
            state = response.json()
            self.assertIsNone(state["chat"])
            self.assertIsNone(state["embedding"])
            self.assertTrue({"openai", "google", "anthropic", "groq", "ollama", "openrouter", "custom"}
                            .issubset({provider["id"] for provider in state["providers"]["chat"]}))
            self.assertTrue({"openai", "google", "ollama", "custom"}
                            .issubset({provider["id"] for provider in state["providers"]["embedding"]}))
            for template in state["templates"]:
                self.assertTrue(template["label"])
                self.assertTrue(template["description"])
            for model_id in ("gemini-3.5-flash-lite", "gemini-embedding-001", "qwen/qwen3.8-27b", "openrouter/free"):
                self.assertIn(model_id, response.text)


    @staticmethod
    def chat(**overrides):
        config = {"kind": "chat", "provider": "openai", "model": "gpt-example",
                  "api_key": "test-chat-provider-key"}
        return {**config, **overrides}

    @staticmethod
    def embedding(**overrides):
        config = {"kind": "embedding", "provider": "google", "model": "gemini-embedding-001",
                  "api_key": "test-embedding-provider-key"}
        return {**config, **overrides}

    def save(self, admin, payload):
        result = admin.post("/api/admin/models", json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        if payload.get("api_key"):
            self.assertNotIn(payload["api_key"], result.text)
        return result.json()

    def test_only_administrator_can_read_save_or_test_configuration(self):
        with TestClient(self.app) as admin, TestClient(self.app) as visitor:
            self.owner(admin)
            for path in ("/api/admin/models", "/api/admin/models/test"):
                self.assertEqual(visitor.post(path, json=self.chat()).status_code, 401)
            self.assertEqual(visitor.get("/api/admin/models").status_code, 401)
            self.assertEqual(admin.post("/api/admin/registration", json={
                "mode": "public", "emails": [], "domains": [],
            }).status_code, 200)
            self.assertEqual(visitor.post("/api/auth/register", json={
                "email": "visitor@example.test", "password": "visitor-test-password",
            }).status_code, 200)
            self.assertEqual(visitor.get("/api/admin/models").status_code, 403)
            for path in ("/api/admin/models", "/api/admin/models/test"):
                self.assertEqual(visitor.post(path, json=self.chat()).status_code, 403)
                self.assertEqual(admin.post(path, json=self.chat(), headers={
                    "Origin": "https://attacker.example.test",
                }).status_code, 403)
            self.assertIsNone(admin.get("/api/admin/models").json()["chat"])

    def test_independent_chat_and_embedding_configurations_persist_across_restart(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            state = self.save(admin, self.chat())
            self.assertEqual(state["chat"]["provider"], "openai")
            self.assertIsNone(state["embedding"])
            state = self.save(admin, self.embedding())
            self.assertEqual(state["chat"]["model"], "gpt-example")
            self.assertEqual(state["embedding"]["model"], "gemini-embedding-001")
            self.assertEqual(state["embedding"]["provider"], "google")
            self.assertTrue(state["chat"]["api_key_set"])
            self.assertTrue(state["embedding"]["api_key_set"])
        with TestClient(create_app()) as admin:
            self.assertEqual(admin.post("/api/auth/login", json={
                "email": "owner@example.test", "password": "owner-test-password",
            }).status_code, 200)
            saved = admin.get("/api/admin/models")
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json()["chat"], state["chat"])
            self.assertEqual(saved.json()["embedding"], state["embedding"])
            for secret in ("test-chat-provider-key", "test-embedding-provider-key"):
                self.assertNotIn(secret, saved.text)

    def test_save_without_reentering_key_preserves_matching_provider_credential(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            self.save(admin, self.chat())
            self.save(admin, self.embedding())
            updated = self.chat(model="gpt-replacement")
            del updated["api_key"]
            state = self.save(admin, updated)
            self.assertEqual(state["chat"]["model"], "gpt-replacement")
            self.assertEqual(state["embedding"]["model"], "gemini-embedding-001")
            self.assertTrue(state["chat"]["api_key_set"])
            with patch("services.model_service.create_model") as factory:
                sdk = MagicMock()
                factory.return_value = sdk
                response = admin.post("/api/admin/models/test", json=updated)
                self.assertEqual(response.status_code, 200, response.text)
                kind, config = factory.call_args.args
                self.assertEqual(kind, "chat")
                self.assertEqual(config.api_key.get_secret_value(), "test-chat-provider-key")
                sdk.invoke.assert_called_once()
                sdk.embed_query.assert_not_called()
            with patch("services.model_service.create_model") as factory:
                sdk = MagicMock()
                factory.return_value = sdk
                updated_embedding = self.embedding()
                del updated_embedding["api_key"]
                response = admin.post("/api/admin/models/test", json=updated_embedding)
                self.assertEqual(response.status_code, 200, response.text)
                kind, config = factory.call_args.args
                self.assertEqual(kind, "embedding")
                self.assertEqual(config.api_key.get_secret_value(), "test-embedding-provider-key")
                sdk.embed_query.assert_called_once()
                sdk.invoke.assert_not_called()

    def test_test_connection_uses_unsaved_form_and_does_not_persist(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            self.save(admin, self.chat())
            proposed = self.chat(model="gpt-unsaved", api_key="unsaved-test-key")
            with patch("services.model_service.create_model") as factory:
                sdk = MagicMock()
                factory.return_value = sdk
                result = admin.post("/api/admin/models/test", json=proposed)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertTrue(result.json()["ok"])
                kind, config = factory.call_args.args
                self.assertEqual(kind, "chat")
                self.assertEqual(config.model, "gpt-unsaved")
                self.assertEqual(config.api_key.get_secret_value(), "unsaved-test-key")
                sdk.invoke.assert_called_once()
            state = admin.get("/api/admin/models").json()
            self.assertEqual(state["chat"]["model"], "gpt-example")
            self.assertIsNone(state["embedding"])
            with patch("services.model_service.create_model") as factory:
                factory.side_effect = RuntimeError("provider refused unsaved-test-key")
                result = admin.post("/api/admin/models/test", json=proposed)
                self.assertEqual(result.status_code, 502, result.text)
                self.assertNotIn("unsaved-test-key", result.text)
            self.assertEqual(admin.get("/api/admin/models").json()["chat"], state["chat"])

    def test_portable_configuration_never_reuses_key_for_different_provider_or_endpoint(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            self.save(admin, self.chat())
            for proposed in (
                {"kind": "chat", "provider": "groq", "model": "qwen-example"},
                {"kind": "chat", "provider": "openai", "model": "gpt-example",
                 "base_url": "https://other.example.test/v1"},
            ):
                with patch("services.model_service.create_model") as factory:
                    result = admin.post("/api/admin/models/test", json=proposed)
                    self.assertEqual(result.status_code, 422, result.text)
                    factory.assert_not_called()
                self.assertEqual(admin.post("/api/admin/models", json=proposed).status_code, 422)
                self.assertEqual(admin.get("/api/admin/models").json()["chat"]["provider"], "openai")

    def test_invalid_configuration_and_validation_errors_do_not_echo_key(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            invalid_requests = [
                {"kind": "chat", "provider": "openai", "api_key": "dummy-validator-secret"},
                self.chat(provider="arbitrary.module.Class"),
                self.chat(base_url="file:///tmp/ownchat-test"),
                self.chat(parameters={"model_kwargs": {"api_key": "dummy-validator-secret"}}),
                {"kind": "chat", "provider": "openai", "model": "gpt-example"},
            ]
            with patch("services.model_service.create_model") as factory:
                for payload in invalid_requests:
                    for path in ("/api/admin/models", "/api/admin/models/test"):
                        result = admin.post(path, json=payload)
                        self.assertEqual(result.status_code, 422, result.text)
                        self.assertNotIn("dummy-validator-secret", result.text)
                        self.assertNotIn("test-chat-provider-key", result.text)
                factory.assert_not_called()
            self.assertIsNone(admin.get("/api/admin/models").json()["chat"])


    def test_keyless_compatible_provider_can_clear_previous_key_explicitly(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            local = self.chat(provider="custom", base_url="http://localhost:8080/v1")
            self.assertTrue(self.save(admin, local)["chat"]["api_key_set"])
            local["api_key"] = ""
            self.assertFalse(self.save(admin, local)["chat"]["api_key_set"])
            del local["api_key"]
            with patch("services.model_service.create_model") as factory:
                factory.return_value = MagicMock()
                result = admin.post("/api/admin/models/test", json=local)
                self.assertEqual(result.status_code, 200, result.text)
                _, candidate = factory.call_args.args
                self.assertFalse(candidate.api_key and candidate.api_key.get_secret_value())

    def test_optional_cohere_catalog_and_validation_exclude_unsupported_token_limit(self):
        with patch("services.model_service.find_spec", return_value=object()):
            with TestClient(self.app) as admin:
                self.owner(admin)
                response = admin.get("/api/admin/models")
                self.assertEqual(response.status_code, 200, response.text)
                providers = {item["id"]: item for item in response.json()["providers"]["chat"]}
                self.assertIn("cohere", providers)
                self.assertNotIn("max_tokens", providers["cohere"]["parameters"])
                self.assertIn("temperature", providers["cohere"]["parameters"])
                self.assertIn("max_tokens", providers["openai"]["parameters"])
                valid = self.chat(provider="cohere", model="command-example",
                                  parameters={"temperature": 0.2, "timeout": 15})
                saved = self.save(admin, valid)["chat"]
                unsupported = {**valid, "parameters": {"max_tokens": 128}}
                with patch("services.model_service.create_model") as factory:
                    for endpoint in ("/api/admin/models", "/api/admin/models/test"):
                        result = admin.post(endpoint, json=unsupported)
                        self.assertEqual(result.status_code, 422, result.text)
                    factory.assert_not_called()
                self.assertEqual(admin.get("/api/admin/models").json()["chat"], saved)

    def test_advanced_parameters_saved_and_passed_only_for_selected_model(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            payload = self.chat(parameters={"temperature": 0.2, "max_tokens": 128})
            state = self.save(admin, payload)
            self.assertEqual(state["chat"]["parameters"], {"temperature": 0.2, "max_tokens": 128})
            self.assertIsNone(state["embedding"])
            with patch("services.model_service.create_model") as factory:
                factory.return_value = MagicMock()
                result = admin.post("/api/admin/models/test", json=payload)
                self.assertEqual(result.status_code, 200, result.text)
                _, candidate = factory.call_args.args
                self.assertEqual(candidate.parameters, {"temperature": 0.2, "max_tokens": 128})


if __name__ == "__main__":
    unittest.main()
