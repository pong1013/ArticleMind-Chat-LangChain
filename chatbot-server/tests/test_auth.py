"""Exercise the public bootstrap and administrator API."""
import os
import hashlib
import sqlite3
import time
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import create_app


class AuthTests(unittest.TestCase):
    def test_fresh_instance_reports_uninitialized_and_protects_admin(self):
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': data_dir,
            'OWNCHAT_SETUP_CODE': 'test-installation-code',
        }), TestClient(create_app()) as client:
            self.assertEqual(client.get('/api/auth/status').json(), {
                'initialized': False, 'authenticated': False, 'role': None,
                'account_id': None, 'signup_mode': 'closed', 'google_client_id': None,
            })
            self.assertEqual(client.get('/api/admin/status').status_code, 401)

    def test_public_registration_creates_user_without_administrator_access(self):
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': data_dir, 'OWNCHAT_SETUP_CODE': 'test-installation-code',
        }), TestClient(create_app()) as client:
            self.assertEqual(client.post('/api/auth/setup', json={
                'email': 'owner@example.test', 'password': 'owner-password', 'setup_code': 'test-installation-code',
            }).status_code, 200)
            self.assertEqual(client.post('/api/admin/registration', json={
                'mode': 'public', 'emails': [], 'domains': [],
            }).status_code, 200)
            client.post('/api/auth/logout')
            self.assertEqual(client.post('/api/auth/register', json={
                'email': 'visitor@example.test', 'password': 'visitor-password',
            }).json(), {'role': 'user'})
            self.assertEqual(client.get('/api/admin/status').status_code, 403)
            client.post('/api/auth/logout')
            self.assertEqual(client.post('/api/auth/login', json={
                'email': 'visitor@example.test', 'password': 'visitor-password',
            }).json(), {'role': 'user'})

    def test_google_token_with_wrong_issuer_is_rejected(self):
        from google.auth.exceptions import GoogleAuthError

        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': data_dir, 'OWNCHAT_SETUP_CODE': 'test-installation-code',
            'OWNCHAT_GOOGLE_CLIENT_ID': 'test-client',
        }), TestClient(create_app()) as client, patch(
            'google.oauth2.id_token.verify_oauth2_token', side_effect=GoogleAuthError('Wrong issuer')
        ):
            response = client.post('/api/auth/google', json={
                'credential': 'wrong-issuer-token', 'setup_code': 'test-installation-code',
            })
            self.assertEqual(response.status_code, 401)
            self.assertFalse(client.get('/api/auth/status').json()['authenticated'])


    def test_legacy_administrator_with_whitespace_can_sign_in_after_upgrade(self):
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': data_dir, 'OWNCHAT_SETUP_CODE': 'test-installation-code',
        }):
            # T1 stores the casefolded address without stripping whitespace.
            salt = bytes(16)
            password = 'legacy-password'
            token = 'legacy-session'
            with sqlite3.connect(Path(data_dir) / 'ownchat.sqlite3') as db:
                db.executescript("""
                    CREATE TABLE administrator (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        email TEXT UNIQUE NOT NULL, salt BLOB NOT NULL,
                        password_hash BLOB NOT NULL
                    );
                    CREATE TABLE sessions (
                        token_hash TEXT PRIMARY KEY, expires_at INTEGER NOT NULL
                    );
                """)
                db.execute('INSERT INTO administrator VALUES (1, ?, ?, ?)', (
                    '\towner@example.test ', salt,
                    hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600_000),
                ))
                db.execute('INSERT INTO sessions VALUES (?, ?)', (
                    hashlib.sha256(token.encode()).hexdigest(), int(time.time()) + 3600,
                ))
            with TestClient(create_app()) as client:
                client.cookies.set('ownchat_session', token)
                self.assertEqual(client.get('/api/admin/status').status_code, 200)
                self.assertEqual(client.post('/api/auth/logout').status_code, 200)
                self.assertEqual(client.post('/api/auth/login', json={
                    'email': 'Owner@example.test', 'password': password,
                }).json(), {'role': 'admin'})


    def test_domain_registration_uses_google_hosted_domain(self):
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': data_dir, 'OWNCHAT_SETUP_CODE': 'test-installation-code',
            'OWNCHAT_GOOGLE_CLIENT_ID': 'test-client',
        }), TestClient(create_app()) as client:
            self.assertEqual(client.post('/api/auth/setup', json={
                'email': 'owner@example.test', 'password': 'owner-password',
                'setup_code': 'test-installation-code',
            }).status_code, 200)
            self.assertEqual(client.post('/api/admin/registration', json={
                'mode': 'restricted', 'emails': ['allowed@gmail.com'],
                'domains': ['gmail.com', 'workspace.example'],
            }).status_code, 200)
            client.post('/api/auth/logout')
            with patch('main.verify_google_identity', return_value={
                'sub': 'personal-gmail', 'email': 'unlisted@gmail.com', 'email_verified': True,
            }):
                self.assertEqual(client.post('/api/auth/google', json={
                    'credential': 'personal-token',
                }).status_code, 403)
            with patch('main.verify_google_identity', return_value={
                'sub': 'workspace-alias', 'email': 'user@alias.example',
                'email_verified': True, 'hd': 'WORKSPACE.EXAMPLE',
            }):
                self.assertEqual(client.post('/api/auth/google', json={
                    'credential': 'workspace-token',
                }).json(), {'role': 'user'})
            client.post('/api/auth/logout')
            with patch('main.verify_google_identity', return_value={
                'sub': 'allowed-gmail', 'email': 'allowed@gmail.com', 'email_verified': True,
            }):
                self.assertEqual(client.post('/api/auth/google', json={
                    'credential': 'allowed-token',
                }).json(), {'role': 'user'})
