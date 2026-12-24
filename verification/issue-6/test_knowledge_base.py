"""HTTP acceptance coverage for Knowledge Base administration and version publication."""
import io
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "chatbot-server"))
from main import create_app


KNOWLEDGE = "/api/admin/knowledge"
SETUP = KNOWLEDGE + "/setup"


def pdf_document(text):
    """Minimal, text-bearing PDF with valid offsets and cross-reference table."""
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    ]
    document = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(document))
        document.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    cross_reference = len(document)
    document.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        document.extend(f"{offset:010d} 00000 n \n".encode())
    document.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{cross_reference}\n%%EOF\n".encode())
    return bytes(document)


def docx_document(text):
    """Minimal Office Open XML Word document containing a single paragraph."""
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("[Content_Types].xml", """
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>
""")
        archive.writestr("_rels/.rels", """
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
""")
        archive.writestr("word/document.xml", f"""
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body>
</w:document>
""")
    return package.getvalue()


class ControlledProvider:
    """Provider-boundary fake that records selected models and supplied text."""
    def __init__(self):
        self.embedding_documents = []
        self.embedding_queries = []
        self.chat_calls = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.block_model = None
        self.fail_model = None
        self.fail_chat_model = None
        self.document_dimensions = 2

    def factory(self, kind, config):
        provider = self

        class SDK:
            def embed_documents(self, texts):
                provider.embedding_documents.append((config.model, list(texts)))
                if config.model == provider.block_model:
                    provider.started.set()
                    if not provider.release.wait(timeout=10):
                        raise RuntimeError("test timed out waiting for release")
                if config.model == provider.fail_model:
                    raise RuntimeError("provider refused knowledge-private-key")
                return [[1.0] + [0.0] * (provider.document_dimensions - 1) for _ in texts]

            def embed_query(self, text):
                provider.embedding_queries.append((config.model, text))
                return [1.0, 0.0]

            def invoke(self, messages):
                provider.chat_calls.append((config.model, repr(messages)))
                if config.model == provider.fail_chat_model:
                    raise RuntimeError("chat refused knowledge-private-key")
                return SimpleNamespace(content=f"answer from {config.model}")

        return SDK()


class KnowledgeBaseAcceptance(unittest.TestCase):
    def setUp(self):
        data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(data_dir.cleanup)
        environment = patch.dict(os.environ, {
            "OWNCHAT_DATA_DIR": data_dir.name,
            "OWNCHAT_SETUP_CODE": "knowledge-setup-code",
            "OWNCHAT_SECURE_COOKIE": "false",
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.app = create_app()

    def owner(self, admin):
        response = admin.post("/api/auth/setup", json={
            "setup_code": "knowledge-setup-code",
            "email": "owner@example.test",
            "password": "owner-test-password",
        })
        self.assertEqual(response.status_code, 200, response.text)

    def test_unconfigured_administrator_can_view_empty_knowledge_base(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            response = admin.get(KNOWLEDGE)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["sources"], [])
            setup = response.json()["setup"]
            self.assertEqual(setup["status"], "idle")
            self.assertIsNone(setup["active_version"])


    def upload(self, admin, filename, content, *, source_id=None):
        path = KNOWLEDGE + "/files"
        files = {"file": (filename, content, "application/octet-stream")}
        response = admin.put(f"{path}/{source_id}", files=files) if source_id else admin.post(path, files=files)
        self.assertIn(response.status_code, (200, 201), response.text)
        return response.json()

    def save_models(self, admin, suffix="original"):
        for kind in ("chat", "embedding"):
            response = admin.post("/api/admin/models", json={
                "kind": kind, "provider": "custom", "model": f"{kind}-{suffix}",
                "base_url": "https://provider.example.test/v1", "api_key": "knowledge-private-key",
            })
            self.assertEqual(response.status_code, 200, response.text)

    def poll(self, admin, status, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = admin.get(SETUP)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn("knowledge-private-key", response.text)
            state = response.json()
            if state["status"] == status:
                return state
            if state["status"] in {"failed", "ready"} and status in {"failed", "ready"}:
                self.fail(f"Expected {status}, got {state}")
            time.sleep(0.02)
        self.fail(f"Setup did not reach {status}")

    def start(self, admin):
        response = admin.post(SETUP)
        self.assertEqual(response.status_code, 202, response.text)

    def ask(self, admin, expected_model):
        response = admin.post(KNOWLEDGE + "/test", json={"question": "What does the knowledge base say?"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["answer"], f"answer from {expected_model}")
        return response.json()

    def test_administrator_only_source_management_and_setup(self):
        with TestClient(self.app) as admin, TestClient(self.app) as visitor:
            self.owner(admin)
            self.assertEqual(visitor.get(KNOWLEDGE).status_code, 401)
            self.assertEqual(visitor.get(SETUP).status_code, 401)
            self.assertEqual(visitor.post(SETUP).status_code, 401)
            self.assertEqual(visitor.post(KNOWLEDGE + "/files", files={"file": ("data.txt", b"unknown")}).status_code, 401)
            self.assertEqual(admin.post("/api/admin/registration", json={"mode": "public", "emails": [], "domains": []}).status_code, 200)
            self.assertEqual(visitor.post("/api/auth/register", json={"email": "visitor@example.test", "password": "visitor-test-password"}).status_code, 200)
            self.assertEqual(visitor.get(KNOWLEDGE).status_code, 403)
            self.assertEqual(visitor.get(SETUP).status_code, 403)
            self.assertEqual(visitor.post(SETUP).status_code, 403)
            self.assertEqual(visitor.post(KNOWLEDGE + "/urls", json={"url": "https://example.com/page"}).status_code, 403)
            source = self.upload(admin, "owner.txt", b"private owner source")
            self.assertEqual(visitor.delete(KNOWLEDGE + f"/sources/{source['id']}").status_code, 403)
            self.assertEqual(visitor.put(KNOWLEDGE + f"/files/{source['id']}", files={"file": ("replace.txt", b"malicious")}).status_code, 403)
            self.assertEqual(visitor.post(KNOWLEDGE + "/test", json={"question": "secret?"}).status_code, 403)
            self.assertEqual(admin.post(SETUP, headers={"Origin": "https://attacker.example.test"}).status_code, 403)
            self.assertEqual(admin.delete(KNOWLEDGE + f"/sources/{source['id']}", headers={"Origin": "https://attacker.example.test"}).status_code, 403)

    def test_real_document_formats_and_webpage_are_embedded(self):
        provider = ControlledProvider()
        with TestClient(self.app) as admin:
            self.owner(admin)
            self.save_models(admin)
            for filename, contents in [
                ("guide.pdf", pdf_document("UniquePdfMarker")),
                ("policy.docx", docx_document("UniqueWordMarker")),
                ("notes.md", b"# UniqueMarkdownMarker"),
                ("description.txt", b"UniqueTextMarker"),
                ("data.csv", b"field,value\nunique,UniqueCsvMarker"),
            ]:
                self.upload(admin, filename, contents)
            with patch("services.model_service.create_model", side_effect=provider.factory), patch(
                "services.knowledge_service.fetch_public_html",
                return_value="<html><body><h1>UniqueWebMarker</h1></body></html>",
            ):
                response = admin.post(KNOWLEDGE + "/urls", json={"url": "https://example.com/page"})
                self.assertIn(response.status_code, (200, 201), response.text)
                self.assertEqual(len(admin.get(KNOWLEDGE).json()["sources"]), 6)
                self.start(admin)
                state = self.poll(admin, "ready")
                self.assertIsNotNone(state["active_version"])
                self.assertEqual(state["progress"], 100)
                self.assertTrue(provider.chat_calls, "Setup must test the configured chat model")
                contents = " ".join(text for _, batch in provider.embedding_documents for text in batch)
                for marker in ("UniquePdfMarker", "UniqueWordMarker", "UniqueMarkdownMarker", "UniqueTextMarker", "UniqueCsvMarker", "UniqueWebMarker"):
                    self.assertIn(marker, contents)
                self.assertEqual({model for model, _ in provider.embedding_documents}, {"embedding-original"})
                self.assertEqual(self.ask(admin, "chat-original")["active_version"], state["active_version"])

    def test_declared_big5_webpage_is_indexed_without_corruption(self):
        provider = ControlledProvider()
        marker = "繁體中文知識庫"
        response = Mock(status=200)
        response.getheader.side_effect = lambda name, default=None: (
            'text/html; charset="Big5"' if name.lower() == 'content-type' else default
        )
        response.read.return_value = f"<html><body><h1>{marker}</h1></body></html>".encode("big5")
        connection = Mock()
        connection.getresponse.return_value = response
        with TestClient(self.app) as admin:
            self.owner(admin)
            self.save_models(admin)
            with patch("services.model_service.create_model", side_effect=provider.factory), patch(
                "services.knowledge_service.socket.getaddrinfo",
                return_value=[(2, 1, 6, '', ('93.184.216.34', 443))],
            ), patch("services.knowledge_service.http.client.HTTPSConnection", return_value=connection):
                self.assertIn(admin.post(KNOWLEDGE + "/urls", json={"url": "https://example.com/big5"}).status_code, (200, 201))
                self.start(admin)
                state = self.poll(admin, "ready")
                contents = " ".join(text for _, batch in provider.embedding_documents for text in batch)
                self.assertIn(marker, contents)
                self.assertEqual(self.ask(admin, "chat-original")["active_version"], state["active_version"])
                self.assertIn(marker, provider.chat_calls[-1][1])
                connection.request.assert_called_once()

    def test_invalid_webpage_encoding_never_replaces_active_version(self):
        provider = ControlledProvider()
        with TestClient(self.app) as admin, patch("services.model_service.create_model", side_effect=provider.factory):
            self.owner(admin)
            self.save_models(admin)
            self.upload(admin, "stable.txt", b"StablePublishedGuide")
            self.start(admin)
            original = self.poll(admin, "ready")["active_version"]
            self.assertIn(admin.post(KNOWLEDGE + "/urls", json={"url": "https://example.com/invalid"}).status_code, (200, 201))
            connection = Mock()
            response = Mock(status=200)
            connection.getresponse.return_value = response
            with patch("services.knowledge_service.socket.getaddrinfo", return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]), patch(
                "services.knowledge_service.http.client.HTTPSConnection", return_value=connection
            ):
                for charset, content in (("unsupported-invalid-charset", b"<html>Unexpected marker</html>"), ("utf-8", b"<html>\xffUnexpected marker</html>")):
                    with self.subTest(charset=charset):
                        response.getheader.side_effect = lambda name, default=None: (
                            "text/html; charset=" + charset if name.lower() == "content-type" else default
                        )
                        response.read.return_value = content
                        self.start(admin)
                        state = self.poll(admin, "failed")
                        self.assertEqual(state["active_version"], original)
                        self.assertTrue(state["error"])
                        self.assertEqual(self.ask(admin, "chat-original")["active_version"], original)
                        self.assertIn("StablePublishedGuide", provider.chat_calls[-1][1])
                        self.assertNotIn("Unexpected marker", provider.chat_calls[-1][1])

    def test_sources_can_be_replaced_deleted_and_persist_across_restart(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            first = self.upload(admin, "replace.txt", b"original")
            second = self.upload(admin, "discard.md", b"# discarded")
            self.upload(admin, "replacement.csv", b"field,value\nx,changed", source_id=first["id"])
            self.assertEqual(admin.delete(KNOWLEDGE + f"/sources/{second['id']}").status_code, 200)
            with patch("services.knowledge_service.fetch_public_html", return_value="<html>mock</html>"):
                response = admin.post(KNOWLEDGE + "/urls", json={"url": "https://example.com/old"})
                self.assertIn(response.status_code, (200, 201), response.text)
                url_source = response.json()
                response = admin.put(KNOWLEDGE + f"/urls/{url_source['id']}", json={"url": "https://example.com/new"})
                self.assertEqual(response.status_code, 200, response.text)
            source_ids = {source["id"] for source in admin.get(KNOWLEDGE).json()["sources"]}
            self.assertEqual(len(source_ids), 2)
            self.assertNotIn(second["id"], source_ids)
        with TestClient(create_app()) as admin:
            self.assertEqual(admin.post("/api/auth/login", json={"email": "owner@example.test", "password": "owner-test-password"}).status_code, 200)
            persisted = admin.get(KNOWLEDGE).json()["sources"]
            self.assertEqual({source["id"] for source in persisted}, source_ids)
            self.assertIn("replacement.csv", {source["name"] for source in persisted})

    def test_source_mutations_reject_ids_outside_the_supported_range(self):
        with TestClient(self.app, raise_server_exceptions=False) as admin:
            self.owner(admin)
            for source_id in (0, 9223372036854775808):
                paths = {
                    "files": ("PUT", {"files": {"file": ("replace.txt", b"replacement")}}),
                    "urls": ("PUT", {"json": {"url": "https://example.com/replacement"}}),
                    "sources": ("DELETE", {}),
                }
                for kind, (method, payload) in paths.items():
                    with self.subTest(kind=kind, source_id=source_id):
                        response = admin.request(method, f"{KNOWLEDGE}/{kind}/{source_id}", **payload)
                        self.assertEqual(response.status_code, 422, response.text)

    def test_source_validation_rejects_unsupported_oversized_and_private_inputs(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            for filename in ("malware.exe", "../outside.txt", "nested/inside.txt", "nested\\inside.txt"):
                response = admin.post(KNOWLEDGE + "/files", files={"file": (filename, b"bad upload")})
                self.assertEqual(response.status_code, 422, (filename, response.text))
            response = admin.post(KNOWLEDGE + "/files", files={"file": ("too-large.txt", b"x" * (10 * 1024 * 1024 + 1))})
            self.assertEqual(response.status_code, 413, response.text)
            for url in ("file:///etc/passwd", "http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/", "https://user:pass@example.com/"):
                response = admin.post(KNOWLEDGE + "/urls", json={"url": url})
                self.assertEqual(response.status_code, 422, (url, response.text))
            self.assertEqual(admin.get(KNOWLEDGE).json()["sources"], [])

    def test_setup_requires_saved_model_configuration(self):
        with TestClient(self.app) as admin:
            self.owner(admin)
            self.upload(admin, "guide.txt", b"content ready for setup")
            response = admin.post(SETUP)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertIsNone(admin.get(SETUP).json()["active_version"])

    def test_failed_update_preserves_active_version_and_model_snapshot_until_retry(self):
        provider = ControlledProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory):
            with TestClient(self.app) as admin:
                self.owner(admin)
                self.save_models(admin)
                source = self.upload(admin, "guide.txt", b"OriginalPublishedGuide")
                self.start(admin)
                original = self.poll(admin, "ready")["active_version"]
                answer = self.ask(admin, "chat-original")
                self.assertEqual(answer["active_version"], original)
                self.assertIn("OriginalPublishedGuide", provider.chat_calls[-1][1])

                self.save_models(admin, "candidate")
                self.upload(admin, "updated.txt", b"ReplacementCandidateGuide", source_id=source["id"])
                provider.block_model = "embedding-candidate"
                provider.fail_model = "embedding-candidate"

                setup_response = []
                def invoke_setup():
                    setup_response.append(admin.post(SETUP))

                thread = threading.Thread(target=invoke_setup, daemon=True)
                thread.start()
                try:
                    self.assertTrue(provider.started.wait(timeout=10), "Candidate setup did not reach embedding")
                    state = admin.get(SETUP).json()
                    self.assertEqual(state["status"], "running")
                    self.assertEqual(state["active_version"], original)
                    self.assertEqual(admin.post(SETUP).status_code, 409)
                    answer = self.ask(admin, "chat-original")
                    self.assertEqual(answer["active_version"], original)
                    self.assertEqual(provider.embedding_queries[-1][0], "embedding-original")
                    self.assertIn("OriginalPublishedGuide", provider.chat_calls[-1][1])
                    self.assertNotIn("ReplacementCandidateGuide", provider.chat_calls[-1][1])
                finally:
                    provider.release.set()
                    thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
                self.assertEqual(setup_response[0].status_code, 202)
                failed = self.poll(admin, "failed")
                self.assertEqual(failed["active_version"], original)
                self.assertTrue(failed["error"])
                self.assertNotIn("knowledge-private-key", failed["error"])
                self.assertEqual(self.ask(admin, "chat-original")["active_version"], original)

            with TestClient(create_app()) as admin:
                self.assertEqual(admin.post("/api/auth/login", json={"email": "owner@example.test", "password": "owner-test-password"}).status_code, 200)
                self.assertEqual(admin.get(SETUP).json()["active_version"], original)
                self.assertEqual(self.ask(admin, "chat-original")["active_version"], original)
                provider.fail_model = None
                provider.block_model = None
                self.start(admin)
                updated = self.poll(admin, "ready")["active_version"]
                self.assertNotEqual(updated, original)
                answer = self.ask(admin, "chat-candidate")
                self.assertEqual(answer["active_version"], updated)
                self.assertEqual(provider.embedding_queries[-1][0], "embedding-candidate")
                self.assertIn("ReplacementCandidateGuide", provider.chat_calls[-1][1])
                self.assertNotIn("OriginalPublishedGuide", provider.chat_calls[-1][1])

    def test_initial_setup_failure_can_be_retried_and_does_not_publish(self):
        provider = ControlledProvider()
        provider.fail_chat_model = "chat-original"
        with patch("services.model_service.create_model", side_effect=provider.factory):
            with TestClient(self.app) as admin:
                self.owner(admin)
                self.save_models(admin)
                self.upload(admin, "initial.txt", b"Initial guide")
                self.start(admin)
                state = self.poll(admin, "failed")
                self.assertIsNone(state["active_version"])
                self.assertTrue(state["error"])
                response = admin.post(KNOWLEDGE + "/test", json={"question": "ready?"})
                self.assertIn(response.status_code, (409, 422))
                provider.fail_chat_model = None
                self.start(admin)
                self.assertIsNotNone(self.poll(admin, "ready")["active_version"])


    def test_interrupted_setup_is_recoverable_and_stale_worker_cannot_publish(self):
        provider = ControlledProvider()
        with patch("services.model_service.create_model", side_effect=provider.factory):
            with TestClient(self.app) as old_admin:
                self.owner(old_admin)
                self.save_models(old_admin)
                source = self.upload(old_admin, "stable.txt", b"StablePublishedGuide")
                self.start(old_admin)
                original = self.poll(old_admin, "ready")["active_version"]

                self.save_models(old_admin, "interrupted")
                self.upload(old_admin, "interrupted.txt", b"InterruptedCandidateGuide", source_id=source["id"])
                provider.block_model = "embedding-interrupted"
                self.start(old_admin)
                try:
                    self.assertTrue(provider.started.wait(timeout=10))
                    with TestClient(create_app()) as recovered_admin:
                        self.assertEqual(recovered_admin.post("/api/auth/login", json={"email": "owner@example.test", "password": "owner-test-password"}).status_code, 200)
                        recovered = recovered_admin.get(SETUP).json()
                        self.assertEqual(recovered["status"], "failed")
                        self.assertEqual(recovered["active_version"], original)
                        self.assertTrue(recovered["error"])
                        self.save_models(recovered_admin, "replacement")
                        self.upload(recovered_admin, "replacement.txt", b"ReplacementPublishedGuide", source_id=source["id"])
                        self.start(recovered_admin)
                        published = self.poll(recovered_admin, "ready")["active_version"]
                        self.assertNotEqual(published, original)

                        # The old background job can complete late, but it cannot replace the newer publication.
                        provider.release.set()
                        deadline = time.monotonic() + 5
                        def interrupted_chat_completed():
                            return any(model == "chat-interrupted" and "InterruptedCandidateGuide" in prompt
                                       for model, prompt in provider.chat_calls)

                        while time.monotonic() < deadline and not interrupted_chat_completed():
                            time.sleep(0.02)
                        self.assertTrue(interrupted_chat_completed(), "Interrupted job did not finish its provider call")
                        # Give the stale worker repeated opportunities to publish its completed response.
                        for _ in range(5):
                            self.assertEqual(recovered_admin.get(SETUP).json()["active_version"], published)
                            time.sleep(0.02)
                        answer = self.ask(recovered_admin, "chat-replacement")
                        self.assertEqual(answer["active_version"], published)
                        self.assertIn("ReplacementPublishedGuide", provider.chat_calls[-1][1])
                        self.assertNotIn("InterruptedCandidateGuide", provider.chat_calls[-1][1])
                finally:
                    provider.release.set()


    def test_setup_does_not_publish_unqueryable_embedding_index(self):
        provider = ControlledProvider()
        provider.document_dimensions = 3
        with patch("services.model_service.create_model", side_effect=provider.factory):
            with TestClient(self.app) as admin:
                self.owner(admin)
                self.save_models(admin)
                self.upload(admin, "guide.txt", b"Embeddings need compatible query dimensions")
                self.start(admin)
                failed = self.poll(admin, "failed")
                self.assertIsNone(failed["active_version"])
                self.assertTrue(failed["error"])
                provider.document_dimensions = 2
                self.start(admin)
                ready = self.poll(admin, "ready")
                self.assertEqual(self.ask(admin, "chat-original")["active_version"], ready["active_version"])


if __name__ == "__main__":
    unittest.main()
