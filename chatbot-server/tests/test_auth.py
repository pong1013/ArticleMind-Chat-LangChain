"""Exercise the public bootstrap and administrator API."""
import os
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
            })
            self.assertEqual(client.get('/api/admin/status').status_code, 401)
