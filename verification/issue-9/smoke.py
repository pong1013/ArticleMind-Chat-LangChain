"""Exercise the OwnChat container through its public HTTP interfaces."""

import argparse
from contextlib import ExitStack
from http.cookiejar import CookieJar
import json
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
ANSWER = "The observatory opens at sunset."
PROVIDER = r"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json

class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = request["model"]
        if self.path == "/v1/embeddings" and model == "fixture-embedding":
            inputs = request["input"]
            response = {"object": "list", "model": model, "data": [
                {"object": "embedding", "index": index, "embedding": [0.2, 0.3, 0.5]}
                for index, _ in enumerate(inputs if isinstance(inputs, list) else [inputs])
            ], "usage": {"prompt_tokens": 1, "total_tokens": 1}}
        elif self.path == "/v1/chat/completions" and model == "fixture-chat":
            response = {"id": "fixture", "object": "chat.completion", "created": 1,
                        "model": model, "choices": [{"index": 0, "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "The observatory opens at sunset."}}],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        else:
            self.send_error(400, "Unexpected fixture endpoint or model")
            return
        body = json.dumps(response).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

HTTPServer(("127.0.0.1", 18001), Provider).serve_forever()
"""


def docker(*args):
    return subprocess.check_output(["docker", *args], cwd=ROOT, text=True).strip()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class Browser:
    def __init__(self):
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def request(self, base, path, payload=None, expected=200, *, body=None, content_type=None):
        if payload is not None:
            body = json.dumps(payload).encode()
            content_type = "application/json"
        headers = {"Content-Type": content_type} if content_type else {}
        request = Request(base + path, data=body, headers=headers)
        try:
            response = self.opener.open(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            require(response.code == expected, f"{path}: expected HTTP {expected}, got {response.code}")
            raw = response.read()
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw


def await_value(check, label):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            value = check()
        except (URLError, ConnectionError, TimeoutError):
            value = None
        if value is not None:
            return value
        time.sleep(0.2)
    raise RuntimeError(f"Timed out waiting for {label}")


def build_knowledge(admin, base, expected):
    admin.request(base, "/api/admin/knowledge/setup", {}, expected=202)

    def completed():
        status = admin.request(base, "/api/admin/knowledge/setup")
        return status if status["status"] in {"ready", "failed"} else None

    result = await_value(completed, "knowledge setup")
    require(result["status"] == expected, f"Expected setup {expected}, got {result['status']}")
    return result["active_version"]


def deployment(image, resources, name, setup_code):
    volume = f"{name}-data"
    docker("volume", "create", volume)
    resources.callback(docker, "volume", "rm", volume)
    docker("run", "--pull", "never", "--detach", "--name", name,
           "--publish", "127.0.0.1::3035", "--env", f"OWNCHAT_SETUP_CODE={setup_code}",
           "--mount", f"type=volume,source={volume},target=/app/data", image)
    resources.callback(docker, "container", "rm", "--force", name)


def endpoint(name):
    return "http://" + docker("port", name, "3035/tcp").splitlines()[0]


def smoke(image, name, resources):
    code = uuid4().hex
    credentials = {"email": "owner@example.test", "password": uuid4().hex}
    deployment(image, resources, name, code)
    base = endpoint(name)
    admin, guest = Browser(), Browser()
    status = await_value(lambda: guest.request(base, "/api/auth/status"), "OwnChat")
    require(not status["initialized"], "Fresh deployment is already initialized")
    for path in ("/", "/admin", "/chat"):
        require(b"OwnChat" in guest.request(base, path), f"OwnChat page missing at {path}")
    setup = {**credentials, "setup_code": code}
    admin.request(base, "/api/auth/setup", setup)
    guest.request(base, "/api/auth/setup", setup, expected=409)
    guest.request(base, "/api/admin/models", expected=401)

    docker("exec", "--detach", name, "python", "-c", PROVIDER)
    docker("exec", name, "python", "-c", """
import socket
from time import sleep
for _ in range(50):
    try:
        with socket.create_connection(("127.0.0.1", 18001), timeout=0.2):
            break
    except OSError:
        sleep(0.1)
else:
    raise RuntimeError("Fixture provider did not start")
""")
    model_url = "http://127.0.0.1:18001/v1"
    models = {}
    for kind in ("chat", "embedding"):
        model = {"kind": kind, "provider": "custom", "model": f"fixture-{kind}", "base_url": model_url}
        admin.request(base, "/api/admin/models", model)
        models[kind] = model

    boundary = uuid4().hex
    upload = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="observatory.txt"\r\n'
        f"Content-Type: text/plain\r\n\r\n{ANSWER}\r\n--{boundary}--\r\n"
    ).encode()
    admin.request(base, "/api/admin/knowledge/files", body=upload,
                  content_type=f"multipart/form-data; boundary={boundary}")
    version = build_knowledge(admin, base, "ready")
    require(version is not None, "Setup did not publish an active version")
    admin.request(base, "/api/admin/models", {**models["chat"], "base_url": model_url + "/fail"})
    require(build_knowledge(admin, base, "failed") == version, "Failure replaced active version")
    preview = admin.request(base, "/api/admin/knowledge/test", {"question": "When does it open?"})
    require(preview["answer"] == ANSWER, "Previous knowledge base is unavailable after failure")
    admin.request(base, "/api/admin/models", models["chat"])
    retried_version = build_knowledge(admin, base, "ready")
    require(retried_version > version, "Retry did not publish a new version")
    version = retried_version

    settings = admin.request(base, "/api/admin/chat-settings")
    admin.request(base, "/api/admin/chat-settings",
                  {**settings, "access_mode": "limited", "daily_user_limit": 1, "daily_global_limit": 1})
    guest.request(base, "/api/chat/ask", {"question": "When does it open?"}, expected=403)
    presets = admin.request(base, "/api/admin/presets")["published"]
    require(len(presets) == 3, "Setup did not publish the three default presets")
    preset_path = f"/api/chat/presets/{presets[0]['id']}"
    cached = guest.request(base, preset_path, {})
    require(cached["answer"] == ANSWER and cached["remaining_global"] == 1,
            "Cache failed to return generated answer without using the live quota")
    guest.request(base, preset_path, {}, expected=409)
    admin.request(base, "/api/admin/chat-settings", {**settings, "access_mode": "login"})
    guest.request(base, preset_path, {}, expected=403)
    guest.request(base, "/api/chat/ask", {"question": "When does it open?"}, expected=403)
    admin.request(base, "/api/admin/chat-settings",
                  {**settings, "access_mode": "public", "daily_user_limit": 1, "daily_global_limit": 1})
    live = guest.request(base, "/api/chat/ask", {"question": "When does it open?"})
    require(live["answer"] == ANSWER and live["remaining_global"] == 0, "Live chat/quota check failed")
    Browser().request(base, "/api/chat/ask", {"question": "When does it open?"}, expected=429)

    docker("restart", name)
    base = endpoint(name)
    await_value(lambda: guest.request(base, "/api/auth/status"), "restarted OwnChat")
    Browser().request(base, "/api/auth/login", credentials)
    saved = admin.request(base, "/api/admin/models")
    require(saved["chat"]["model"] == "fixture-chat" and saved["embedding"]["model"] == "fixture-embedding",
            "Model choices did not persist")
    require(admin.request(base, "/api/admin/knowledge/setup")["active_version"] == version,
            "Published version did not persist")
    guest.request(base, preset_path, {}, expected=409)
    require(Browser().request(base, preset_path, {})["answer"] == ANSWER,
            "Restarted cached answer depends on the stopped fixture provider")
    require(guest.request(base, "/api/chat/status")["remaining_global"] == 0,
            "Daily quota usage did not persist")
    print("PASS: OwnChat deployment, one-time setup, knowledge rollback and retry, "
          "chat permissions, quota, cached answers and restart persistence.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", help="Use a previously built local image instead of building one.")
    args = parser.parse_args()
    name = f"ownchat-smoke-{uuid4().hex}"
    with ExitStack() as resources:
        image = args.image or name
        if args.image:
            docker("image", "inspect", image)
        else:
            subprocess.run(["docker", "build", "--tag", image, "."], cwd=ROOT, check=True)
            resources.callback(docker, "image", "rm", image)
        smoke(image, name, resources)


if __name__ == "__main__":
    main()
