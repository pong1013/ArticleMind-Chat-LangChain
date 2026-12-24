"""OwnChat server. The installation can start before any AI model is configured."""
import hmac
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from services.auth_service import AuthStore, SESSION_LIFETIME

COOKIE_NAME = "ownchat_session"


class LoginCredentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class SetupCredentials(LoginCredentials):
    setup_code: str = Field(min_length=1, max_length=1024)
    password: str = Field(min_length=8, max_length=1024)


def create_app():
    app = FastAPI(title="OwnChat")
    data_dir = Path(os.environ.get("OWNCHAT_DATA_DIR", "data"))
    setup_code = os.environ.get("OWNCHAT_SETUP_CODE", "")
    secure_cookie = os.environ.get("OWNCHAT_SECURE_COOKIE", "false").lower() == "true"
    # Delay opening the database until this deployment handles its first request.
    store = None

    def database():
        nonlocal store
        if store is None:
            store = AuthStore(data_dir)
        return store

    def require_same_origin(request):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            raise HTTPException(403, "Cross-origin authentication is not allowed")

    def begin_session(request, response):
        database().revoke(request.cookies.get(COOKIE_NAME))
        response.set_cookie(
            COOKIE_NAME, database().create_session(), max_age=SESSION_LIFETIME,
            httponly=True, secure=secure_cookie, samesite="strict", path="/",
        )
        return {"role": "admin"}

    @app.get("/api/auth/status")
    def auth_status(request: Request):
        authenticated = database().authenticated(request.cookies.get(COOKIE_NAME))
        return {
            "initialized": database().initialized(),
            "authenticated": authenticated,
            "role": "admin" if authenticated else None,
        }

    @app.post("/api/auth/setup")
    def setup(credentials: SetupCredentials, request: Request, response: Response):
        require_same_origin(request)
        if database().initialized():
            raise HTTPException(409, "The administrator has already been registered")
        if not setup_code or not hmac.compare_digest(credentials.setup_code.encode(), setup_code.encode()):
            raise HTTPException(403, "Invalid setup code")
        if not database().claim(credentials.email, credentials.password):
            raise HTTPException(409, "The administrator has already been registered")
        return begin_session(request, response)

    @app.post("/api/auth/login")
    def login(credentials: LoginCredentials, request: Request, response: Response):
        require_same_origin(request)
        if not database().verify(credentials.email, credentials.password):
            raise HTTPException(401, "Invalid email or password")
        return begin_session(request, response)

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        require_same_origin(request)
        database().revoke(request.cookies.get(COOKIE_NAME))
        response.delete_cookie(COOKIE_NAME, path="/", httponly=True, secure=secure_cookie, samesite="strict")
        return {"authenticated": False}

    @app.get("/api/admin/status")
    def admin_status(request: Request):
        if not database().authenticated(request.cookies.get(COOKIE_NAME)):
            raise HTTPException(401, "Administrator authentication is required")
        return {"role": "admin"}

    static_root = Path(os.environ.get("OWNCHAT_STATIC_DIR", Path(__file__).parent / "static")).resolve()

    @app.get("/{client_path:path}", include_in_schema=False)
    def frontend(client_path: str):
        if client_path == "api" or client_path.startswith("api/"):
            raise HTTPException(404)
        file_path = (static_root / client_path).resolve()
        if static_root in file_path.parents and file_path.is_file():
            return FileResponse(file_path)
        if client_path and client_path not in {"admin", "login", "chat", "chatbot"}:
            raise HTTPException(404)
        index = static_root / "index.html"
        if not index.is_file():
            raise HTTPException(404, "Frontend build is not available")
        return FileResponse(index)

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "3035")))
