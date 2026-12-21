"""Persistent administrator credentials and revocable sessions."""
from contextlib import closing, contextmanager
import hashlib
import hmac
import secrets
import sqlite3
import time
from pathlib import Path

SESSION_LIFETIME = 7 * 24 * 60 * 60


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class AuthStore:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "ownchat.sqlite3"
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS administrator (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    email TEXT UNIQUE NOT NULL,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    expires_at INTEGER NOT NULL
                );
            """)

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            yield db

    def initialized(self):
        with self.connection() as db:
            return db.execute("SELECT 1 FROM administrator LIMIT 1").fetchone() is not None

    def claim(self, email, password):
        salt = secrets.token_bytes(16)
        hashed = password_hash(password, salt)
        with self.connection() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO administrator (id, email, salt, password_hash) VALUES (1, ?, ?, ?)",
                (email.casefold(), salt, hashed),
            )
            return cursor.rowcount == 1

    def verify(self, email, password):
        with self.connection() as db:
            account = db.execute(
                "SELECT salt, password_hash FROM administrator WHERE email = ?",
                (email.casefold(),),
            ).fetchone()
        salt, expected = account or (bytes(16), bytes(32))
        return hmac.compare_digest(password_hash(password, salt), expected) and account is not None

    def create_session(self):
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.connection() as db:
            db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            db.execute("INSERT INTO sessions VALUES (?, ?)", (token_digest(token), now + SESSION_LIFETIME))
        return token

    def authenticated(self, token):
        if not token:
            return False
        with self.connection() as db:
            return db.execute(
                "SELECT 1 FROM sessions WHERE token_hash = ? AND expires_at > ?",
                (token_digest(token), int(time.time())),
            ).fetchone() is not None

    def revoke(self, token):
        if token:
            with self.connection() as db:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_digest(token),))
