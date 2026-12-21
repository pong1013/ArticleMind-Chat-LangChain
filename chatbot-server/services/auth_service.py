"""Persistent accounts, registration policy and revocable sessions."""
from contextlib import closing, contextmanager
import hashlib
import hmac
import json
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
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL,
                salt BLOB, password_hash BLOB, google_sub TEXT UNIQUE,
                role TEXT NOT NULL CHECK(role IN ('admin', 'user'))
            )""")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS single_admin ON accounts(role) WHERE role = 'admin'")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='administrator'").fetchone():
                legacy_admin = db.execute(
                    "SELECT id,email,salt,password_hash FROM administrator"
                ).fetchone()
                if legacy_admin:
                    account_id, email, salt, hashed = legacy_admin
                    db.execute(
                        "INSERT INTO accounts (id,email,salt,password_hash,role) VALUES (?,?,?,?,'admin')",
                        (account_id, email.strip().casefold(), salt, hashed),
                    )
                db.execute("DROP TABLE administrator")
            db.execute("""CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY, expires_at INTEGER NOT NULL,
                account_id INTEGER NOT NULL DEFAULT 1 REFERENCES accounts(id) ON DELETE CASCADE
            )""")
            if 'account_id' not in {row[1] for row in db.execute('PRAGMA table_info(sessions)')}:
                db.execute('ALTER TABLE sessions ADD COLUMN account_id INTEGER NOT NULL DEFAULT 1')
            db.execute("""CREATE TABLE IF NOT EXISTS registration (
                id INTEGER PRIMARY KEY CHECK (id = 1), mode TEXT NOT NULL,
                emails TEXT NOT NULL, domains TEXT NOT NULL
            )""")
            db.execute("INSERT OR IGNORE INTO registration VALUES (1, 'closed', '[]', '[]')")

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('PRAGMA foreign_keys = ON')
            yield db

    def initialized(self):
        with self.connection() as db:
            return db.execute("SELECT 1 FROM accounts WHERE role='admin'").fetchone() is not None

    def _create_account(self, email, role, password=None, google_sub=None, hosted_domain=None):
        salt = secrets.token_bytes(16) if password is not None else None
        hashed = password_hash(password, salt) if salt is not None else None
        email = email.strip().casefold()
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            owner_exists = db.execute("SELECT 1 FROM accounts WHERE role='admin'").fetchone()
            if role == 'admin' and owner_exists:
                return None
            if role == 'user':
                if not owner_exists:
                    raise PermissionError('Administrator setup is required')
                mode, emails, domains = db.execute('SELECT mode, emails, domains FROM registration WHERE id=1').fetchone()
                if mode == 'closed':
                    raise PermissionError('Registration is closed')
                if mode == 'restricted':
                    hosted_domain = hosted_domain.casefold() if hosted_domain else None
                    authoritative_email = email.endswith('@gmail.com') or bool(hosted_domain)
                    email_allowed = authoritative_email and email in json.loads(emails)
                    domain_allowed = hosted_domain in json.loads(domains)
                    allowed = google_sub and (email_allowed or domain_allowed)
                    if not allowed:
                        raise PermissionError('Registration requires an allowed Google email or domain')
            try:
                cursor = db.execute('INSERT INTO accounts (email, salt, password_hash, google_sub, role) VALUES (?, ?, ?, ?, ?)',
                                    (email, salt, hashed, google_sub, role))
            except sqlite3.IntegrityError:
                return None
            return (cursor.lastrowid, role)

    def claim(self, email, password=None, google_sub=None):
        return self._create_account(email, 'admin', password, google_sub)

    def register(self, email, password=None, google_sub=None, hosted_domain=None):
        return self._create_account(email, 'user', password, google_sub, hosted_domain)

    def verify(self, email, password):
        with self.connection() as db:
            account = db.execute('SELECT id,role,salt,password_hash FROM accounts WHERE email=? AND password_hash IS NOT NULL',
                                 (email.strip().casefold(),)).fetchone()
        salt, expected = account[2:] if account else (bytes(16), bytes(32))
        if hmac.compare_digest(password_hash(password, salt), expected) and account:
            return account[:2]
        return None

    def verify_google(self, sub):
        with self.connection() as db:
            return db.execute('SELECT id, role FROM accounts WHERE google_sub=?', (sub,)).fetchone()

    def registration(self):
        with self.connection() as db:
            mode, emails, domains = db.execute('SELECT mode, emails, domains FROM registration WHERE id=1').fetchone()
        return {'mode': mode, 'emails': json.loads(emails), 'domains': json.loads(domains)}

    def set_registration(self, mode, emails, domains):
        with self.connection() as db:
            db.execute('UPDATE registration SET mode=?, emails=?, domains=? WHERE id=1',
                       (mode, json.dumps(emails), json.dumps(domains)))
        return self.registration()

    def create_session(self, account_id):
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.connection() as db:
            db.execute('DELETE FROM sessions WHERE expires_at <= ?', (now,))
            db.execute('INSERT INTO sessions (token_hash, expires_at, account_id) VALUES (?, ?, ?)',
                       (token_digest(token), now + SESSION_LIFETIME, account_id))
        return token

    def authenticated(self, token):
        if not token:
            return None
        with self.connection() as db:
            return db.execute('SELECT accounts.id, accounts.role FROM sessions JOIN accounts ON accounts.id=sessions.account_id WHERE token_hash=? AND expires_at>?',
                              (token_digest(token), int(time.time()))).fetchone()

    def revoke(self, token):
        if token:
            with self.connection() as db:
                db.execute('DELETE FROM sessions WHERE token_hash = ?', (token_digest(token),))
