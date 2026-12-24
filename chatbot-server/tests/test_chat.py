import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import create_app


class ChatTests(unittest.TestCase):
    def test_owner_settings_and_unready_public_chat(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': directory, 'OWNCHAT_SETUP_CODE': 'test-code',
        }), TestClient(create_app()) as client:
            self.assertEqual(client.get('/api/admin/chat-settings').status_code, 401)
            self.assertFalse(client.get('/api/chat/status').json()['ready'])
            self.assertEqual(client.post('/api/chat/ask', json={'question': 'Hello'}).status_code, 503)
            self.assertEqual(client.post('/api/auth/setup', json={
                'email': 'owner@example.test', 'password': 'example-password', 'setup_code': 'test-code',
            }).status_code, 200)
            settings = client.get('/api/admin/chat-settings').json()
            settings.update(name='My assistant', access_mode='public', system_prompt='Private guidance')
            self.assertEqual(client.post('/api/admin/chat-settings', json=settings).status_code, 200)
            status = client.get('/api/chat/status').json()
            self.assertEqual(status['name'], 'My assistant')
            self.assertNotIn('system_prompt', status)
