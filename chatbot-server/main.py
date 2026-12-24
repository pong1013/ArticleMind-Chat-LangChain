"""OwnChat server. The installation can start before any AI model is configured."""
from contextlib import asynccontextmanager
import hmac
import os
from pathlib import Path
from urllib.parse import urlsplit
from typing import Annotated, Literal, Optional

from fastapi import FastAPI, HTTPException, Path as PathParam, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from pydantic import BaseModel, ConfigDict, Field

from services.auth_service import AuthStore, SESSION_LIFETIME
from services import chat_service, knowledge_service, model_service

COOKIE_NAME = "ownchat_session"
MAX_SQLITE_INTEGER = 2**63 - 1
SQLitePathId = Annotated[int, PathParam(ge=1, le=MAX_SQLITE_INTEGER)]


class LoginCredentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class SetupCredentials(LoginCredentials):
    setup_code: str = Field(min_length=1, max_length=1024)
    password: str = Field(min_length=8, max_length=1024)


class RegistrationCredentials(LoginCredentials):
    password: str = Field(min_length=8, max_length=1024)


class GoogleCredentials(BaseModel):
    credential: str = Field(min_length=1, max_length=16384)
    setup_code: Optional[str] = Field(default=None, max_length=1024)


class PresetQuestion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: Optional[int] = Field(default=None, ge=1, le=MAX_SQLITE_INTEGER)
    question: str = Field(min_length=1, max_length=4000)


class PresetDraft(BaseModel):
    model_config = ConfigDict(extra='forbid')
    questions: list[PresetQuestion] = Field(max_length=20)


class PresetAnswer(BaseModel):
    model_config = ConfigDict(extra='forbid')
    active_version: int = Field(ge=1)
    answer: str = Field(min_length=1, max_length=knowledge_service.MAX_PRESET_ANSWER)


class RegistrationSettings(BaseModel):
    mode: Literal['public', 'restricted', 'closed']
    emails: list[str] = Field(default_factory=list, max_length=1000)
    domains: list[str] = Field(default_factory=list, max_length=1000)


def verify_google_identity(credential, client_id):
    from google.auth.transport import requests
    from google.auth.exceptions import GoogleAuthError, TransportError
    from google.oauth2 import id_token

    try:
        identity = id_token.verify_oauth2_token(credential, requests.Request(), client_id)
    except TransportError as error:
        raise HTTPException(503, 'Google sign-in is temporarily unavailable') from error
    except GoogleAuthError as error:
        raise ValueError('Invalid Google identity') from error
    if identity.get('email_verified') is not True or not identity.get('email') or not identity.get('sub'):
        raise ValueError('Google identity has no verified email')
    return identity


def create_app():
    data_dir = Path(os.environ.get("OWNCHAT_DATA_DIR", "data"))

    @asynccontextmanager
    async def lifespan(_app):
        knowledge_service.KnowledgeStore(data_dir).recover()
        yield

    app = FastAPI(title="OwnChat", lifespan=lifespan)
    setup_code = os.environ.get("OWNCHAT_SETUP_CODE", "")
    secure_cookie = os.environ.get("OWNCHAT_SECURE_COOKIE", "false").lower() == "true"
    google_client_id = os.environ.get("OWNCHAT_GOOGLE_CLIENT_ID", "")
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

    def begin_session(request, response, account):
        database().revoke(request.cookies.get(COOKIE_NAME))
        response.set_cookie(
            COOKIE_NAME, database().create_session(account[0]), max_age=SESSION_LIFETIME,
            httponly=True, secure=secure_cookie, samesite="strict", path="/",
        )
        return {"role": account[1]}

    @app.get("/api/auth/status")
    def auth_status(request: Request):
        account = database().authenticated(request.cookies.get(COOKIE_NAME))
        return {
            "initialized": database().initialized(),
            "authenticated": bool(account),
            "role": account[1] if account else None,
            "account_id": account[0] if account else None,
            "signup_mode": database().registration()["mode"],
            "google_client_id": google_client_id or None,
        }

    @app.post("/api/auth/setup")
    def setup(credentials: SetupCredentials, request: Request, response: Response):
        require_same_origin(request)
        if database().initialized():
            raise HTTPException(409, "The administrator has already been registered")
        if not setup_code or not hmac.compare_digest(credentials.setup_code.encode(), setup_code.encode()):
            raise HTTPException(403, "Invalid setup code")
        account = database().claim(credentials.email, credentials.password)
        if not account:
            raise HTTPException(409, "The administrator has already been registered")
        return begin_session(request, response, account)

    @app.post("/api/auth/login")
    def login(credentials: LoginCredentials, request: Request, response: Response):
        require_same_origin(request)
        account = database().verify(credentials.email, credentials.password)
        if not account:
            raise HTTPException(401, "Invalid email or password")
        return begin_session(request, response, account)

    def register_account(email, password=None, google_sub=None, hosted_domain=None):
        try:
            account = database().register(email, password, google_sub, hosted_domain)
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        if not account:
            raise HTTPException(409, 'An account already exists for this email')
        return account

    @app.post("/api/auth/register")
    def register(credentials: RegistrationCredentials, request: Request, response: Response):
        require_same_origin(request)
        return begin_session(request, response, register_account(credentials.email, credentials.password))

    @app.post("/api/auth/google")
    def google_login(credentials: GoogleCredentials, request: Request, response: Response):
        require_same_origin(request)
        if not google_client_id:
            raise HTTPException(503, 'Google sign-in is not configured')
        try:
            identity = verify_google_identity(credentials.credential, google_client_id)
        except ValueError as error:
            raise HTTPException(401, 'Invalid Google identity') from error
        if credentials.setup_code is not None:
            if database().initialized():
                raise HTTPException(409, 'The administrator has already been registered')
            if not setup_code or not hmac.compare_digest(credentials.setup_code.encode(), setup_code.encode()):
                raise HTTPException(403, 'Invalid setup code')
            account = database().claim(identity['email'], google_sub=identity['sub'])
            if not account:
                raise HTTPException(409, 'The administrator has already been registered')
        else:
            account = database().verify_google(identity['sub'])
            if not account:
                account = register_account(identity['email'], google_sub=identity['sub'], hosted_domain=identity.get('hd'))
        return begin_session(request, response, account)

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        require_same_origin(request)
        database().revoke(request.cookies.get(COOKIE_NAME))
        response.delete_cookie(COOKIE_NAME, path="/", httponly=True, secure=secure_cookie, samesite="strict")
        return {"authenticated": False}

    def require_admin(request):
        account = database().authenticated(request.cookies.get(COOKIE_NAME))
        if not account:
            raise HTTPException(401, "Administrator authentication is required")
        if account[1] != "admin":
            raise HTTPException(403, "Administrator access is required")

    @app.get("/api/admin/status")
    def admin_status(request: Request):
        require_admin(request)
        return {"role": "admin"}

    @app.get("/api/admin/registration")
    def registration_status(request: Request):
        require_admin(request)
        return database().registration()

    @app.post("/api/admin/registration")
    def registration_settings(settings: RegistrationSettings, request: Request):
        require_admin(request)
        require_same_origin(request)
        emails = sorted(set(email.strip().casefold() for email in settings.emails if email.strip()))
        domains = sorted(set(domain.strip().lower().lstrip('@') for domain in settings.domains if domain.strip()))
        if any(email.count('@') != 1 or not all(email.split('@')) for email in emails):
            raise HTTPException(422, 'Enter valid allowed email addresses')
        if any(not domain or '@' in domain or '/' in domain or ' ' in domain for domain in domains):
            raise HTTPException(422, 'Enter valid allowed domains')
        return database().set_registration(settings.mode, emails, domains)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        if request.url.path.startswith('/api/admin/models'):
            # Validation errors may contain raw submitted credentials in their input fields.
            return JSONResponse({'detail': 'Check the model configuration fields.'}, status_code=422)
        if request.url.path.startswith(('/api/chat/', '/api/admin/chat-settings', '/api/admin/presets')):
            return JSONResponse({'detail': 'Check the chat settings or question.'}, status_code=422)
        if request.url.path.startswith('/api/admin/knowledge'):
            return JSONResponse({'detail': 'Check the submitted knowledge source or question.'}, status_code=422)
        return await request_validation_exception_handler(request, error)

    @app.get('/api/admin/models')
    def model_settings(request: Request):
        require_admin(request)
        return model_service.ModelStore(data_dir).public_settings()

    @app.post('/api/admin/models')
    def save_model(settings: model_service.ModelRequest, request: Request):
        require_admin(request)
        require_same_origin(request)
        store = model_service.ModelStore(data_dir)
        try:
            store.save(settings.kind, settings)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        return store.public_settings()

    @app.post('/api/admin/models/test')
    def test_model(settings: model_service.ModelRequest, request: Request):
        require_admin(request)
        require_same_origin(request)
        store = model_service.ModelStore(data_dir)
        try:
            config = model_service.validate_config(settings.kind, settings, store.get(settings.kind))
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        try:
            model_service.test_connection(settings.kind, config)
        except Exception:
            # Provider exceptions can include authorization headers, API keys or complete URLs.
            raise HTTPException(502, 'Model connection failed. Check the provider, model ID, credentials and service availability.') from None
        return {'ok': True}

    def knowledge():
        return knowledge_service.KnowledgeStore(data_dir)

    class SourceURL(BaseModel):
        url: str = Field(min_length=1, max_length=2048)

    class KnowledgeQuestion(BaseModel):
        question: str = Field(min_length=1, max_length=4000)

    def mutate_source(operation):
        try:
            return operation()
        except KeyError:
            raise HTTPException(404, 'Knowledge source was not found.') from None
        except knowledge_service.KnowledgeError as error:
            raise HTTPException(422, str(error)) from None

    async def read_upload(request):
        # Limit the whole request before multipart parsing can allocate disk space.
        limit = knowledge_service.MAX_SOURCE_BYTES + 64 * 1024
        chunks = bytearray()
        async for chunk in request.stream():
            if len(chunks) + len(chunk) > limit:
                raise HTTPException(413, 'Document is too large. Maximum file size is 10 MiB.')
            chunks.extend(chunk)
        async def receive():
            return {'type': 'http.request', 'body': bytes(chunks), 'more_body': False}
        bounded = Request(request.scope, receive)
        try:
            form = await bounded.form(max_files=1, max_fields=0)
        except Exception:
            raise HTTPException(422, 'Upload one document using the file field.') from None
        try:
            file = form.get('file')
            if not getattr(file, 'filename', None):
                raise HTTPException(422, 'Upload a document using the file field.')
            data = await file.read(knowledge_service.MAX_SOURCE_BYTES + 1)
            if len(data) > knowledge_service.MAX_SOURCE_BYTES:
                raise HTTPException(413, 'Document is too large. Maximum file size is 10 MiB.')
            try:
                return knowledge_service.file_source(file.filename, data)
            except knowledge_service.KnowledgeError as error:
                raise HTTPException(422, str(error)) from None
        finally:
            await form.close()

    @app.get('/api/admin/knowledge')
    def knowledge_status(request: Request):
        require_admin(request)
        return knowledge().public()

    @app.post('/api/admin/knowledge/files')
    async def add_file(request: Request):
        require_admin(request)
        require_same_origin(request)
        source = await read_upload(request)
        return mutate_source(lambda: knowledge().save_source(*source))

    @app.put('/api/admin/knowledge/files/{source_id}')
    async def replace_file(source_id: SQLitePathId, request: Request):
        require_admin(request)
        require_same_origin(request)
        source = await read_upload(request)
        return mutate_source(lambda: knowledge().save_source(*source, source_id=source_id))

    @app.post('/api/admin/knowledge/urls')
    def add_url(source: SourceURL, request: Request):
        require_admin(request)
        require_same_origin(request)
        return mutate_source(lambda: knowledge().save_source(knowledge_service.public_url(source.url), 'url'))

    @app.put('/api/admin/knowledge/urls/{source_id}')
    def replace_url(source_id: SQLitePathId, source: SourceURL, request: Request):
        require_admin(request)
        require_same_origin(request)
        return mutate_source(lambda: knowledge().save_source(
            knowledge_service.public_url(source.url), 'url', source_id=source_id))

    @app.delete('/api/admin/knowledge/sources/{source_id}')
    def delete_source(source_id: SQLitePathId, request: Request):
        require_admin(request)
        require_same_origin(request)
        mutate_source(lambda: knowledge().delete_source(source_id))
        return {'ok': True}

    @app.get('/api/admin/knowledge/setup')
    def setup_progress(request: Request):
        require_admin(request)
        return knowledge().status()

    @app.post('/api/admin/knowledge/setup', status_code=202)
    def start_knowledge_setup(request: Request):
        require_admin(request)
        require_same_origin(request)
        store = knowledge()
        if store.status()['status'] == 'running':
            raise HTTPException(409, 'Setup is already running.')
        chat, embedding = model_service.ModelStore(data_dir).pair()
        if chat is None or embedding is None:
            raise HTTPException(422, 'Save both chat and embedding models before setup.')
        try:
            return store.begin_setup(chat, embedding, chat_store().settings())
        except RuntimeError as error:
            raise HTTPException(409, str(error)) from None
        except knowledge_service.KnowledgeError as error:
            raise HTTPException(422, str(error)) from None

    @app.post('/api/admin/knowledge/test')
    def test_knowledge(question: KnowledgeQuestion, request: Request):
        require_admin(request)
        require_same_origin(request)
        try:
            return knowledge().answer(question.question)
        except knowledge_service.KnowledgeError as error:
            raise HTTPException(422, str(error)) from None
        except Exception:
            raise HTTPException(502, 'Knowledge Base test failed. Check active model availability.') from None

    def chat_store():
        return chat_service.ChatStore(data_dir)

    def visitor(request, response, store):
        account = database().authenticated(request.cookies.get(COOKIE_NAME))
        identity, cookie = store.identity(account, request.cookies.get(chat_service.VISITOR_COOKIE))
        if cookie:
            response.set_cookie(chat_service.VISITOR_COOKIE, cookie, max_age=365 * 24 * 60 * 60,
                                httponly=True, secure=secure_cookie, samesite='strict')
        return identity, account

    @app.get('/api/admin/presets')
    def preset_settings(request: Request, response: Response):
        require_admin(request)
        response.headers['Cache-Control'] = 'no-store'
        return knowledge().preset_settings()

    @app.post('/api/admin/presets')
    def save_presets(draft: PresetDraft, request: Request, response: Response):
        require_admin(request)
        require_same_origin(request)
        response.headers['Cache-Control'] = 'no-store'
        try:
            return knowledge().save_preset_questions(draft.questions)
        except knowledge_service.KnowledgeError as error:
            raise HTTPException(422, str(error)) from None

    @app.post('/api/admin/presets/{preset_id}/answer')
    def edit_preset(preset_id: SQLitePathId, edit: PresetAnswer, request: Request, response: Response):
        require_admin(request)
        require_same_origin(request)
        response.headers['Cache-Control'] = 'no-store'
        try:
            return knowledge().edit_preset_answer(preset_id, edit.active_version, edit.answer)
        except knowledge_service.KnowledgeError as error:
            raise HTTPException(422, str(error)) from None
        except RuntimeError as error:
            raise HTTPException(409, str(error)) from None
        except KeyError:
            raise HTTPException(404, 'Preset question was not found.') from None

    @app.get('/api/admin/chat-settings')
    def chat_settings(request: Request):
        require_admin(request)
        return chat_store().settings()

    @app.post('/api/admin/chat-settings')
    def save_chat_settings(settings: chat_service.ChatSettings, request: Request):
        require_admin(request)
        require_same_origin(request)
        return chat_store().save_settings(settings)

    @app.get('/api/chat/status')
    def chat_status(request: Request, response: Response):
        store = chat_store()
        identity, account = visitor(request, response, store)
        settings = store.settings()
        version = knowledge().status()['active_version']
        remaining = store.usage(identity)
        history = store.history(identity, version)
        if not settings.show_sources:
            for turn in history:
                turn['sources'] = []
        response.headers['Cache-Control'] = 'no-store'
        return {
            **settings.model_dump(include={'name', 'avatar', 'description', 'welcome', 'access_mode'}),
            'ready': version is not None, 'active_version': version, 'authenticated': bool(account),
            'can_ask': version is not None and store.permits_live(settings, account) and all(remaining.values()),
            'signup_mode': database().registration()['mode'],
            'history': history if store.permits_live(settings, account) else [],
            'presets': knowledge().available_presets(identity, version)
            if account or settings.access_mode in ('public', 'limited') else [],
            **remaining,
        }

    @app.post('/api/chat/presets/{preset_id}')
    def use_preset(preset_id: SQLitePathId, request: Request, response: Response):
        require_same_origin(request)
        store = chat_store()
        identity, account = visitor(request, response, store)
        settings = store.settings()
        def reply(data, status=200):
            result = JSONResponse(data, status_code=status, headers={'Cache-Control': 'no-store'})
            if 'set-cookie' in response.headers:
                result.headers['set-cookie'] = response.headers['set-cookie']
            return result
        if not account and settings.access_mode == 'login':
            return reply({'detail': 'Sign in to use preset questions.'}, 403)
        try:
            result = knowledge().consume_preset(identity, preset_id)
        except knowledge_service.KnowledgeError as error:
            return reply({'detail': str(error)}, 503)
        except KeyError:
            return reply({'detail': 'Preset question was not found.'}, 404)
        except RuntimeError as error:
            return reply({'detail': str(error)}, 409)
        if not settings.show_sources:
            result['sources'] = []
        return reply({**result, **store.usage(identity)})

    @app.post('/api/chat/ask')
    def ask_chat(question: KnowledgeQuestion, request: Request):
        require_same_origin(request)
        store = chat_store()
        response = JSONResponse({})
        identity, account = visitor(request, response, store)
        def reply(data, status=200):
            result = JSONResponse(data, status_code=status, headers={'Cache-Control': 'no-store'})
            if 'set-cookie' in response.headers:
                result.headers['set-cookie'] = response.headers['set-cookie']
            return result
        text = question.question.strip()
        if not text:
            return reply({'detail': 'Enter a question.'}, 422)
        try:
            snapshot = knowledge().active_snapshot()
        except knowledge_service.KnowledgeError:
            return reply({'detail': 'The administrator must complete setup before chatting.'}, 503)
        try:
            settings, remaining = store.reserve(identity, account)
        except PermissionError as error:
            return reply({'detail': str(error)}, 403)
        except OverflowError as error:
            return reply({'detail': str(error), **store.usage(identity)}, 429)
        version = snapshot[0]
        try:
            result = chat_service.answer(snapshot, settings, text, store.history(identity, version))
            store.remember(identity, version, text, result)
        except Exception:
            return reply({'detail': 'The AI could not answer. Please try again.', **store.usage(identity)}, 502)
        if not settings.show_sources:
            result['sources'] = []
        return reply({**result, **store.usage(identity)})

    static_root = Path(os.environ.get("OWNCHAT_STATIC_DIR", Path(__file__).parent / "static")).resolve()

    @app.get("/{client_path:path}", include_in_schema=False)
    def frontend(client_path: str):
        if client_path == "api" or client_path.startswith("api/"):
            raise HTTPException(404)
        file_path = (static_root / client_path).resolve()
        if static_root in file_path.parents and file_path.is_file():
            return FileResponse(file_path)
        if client_path and client_path not in {"admin", "login", "register", "chat", "chatbot"}:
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
