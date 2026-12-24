import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import create_app


class PresetTests(unittest.TestCase):
    def test_administrator_can_edit_draft_questions_without_publishing(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': directory, 'OWNCHAT_SETUP_CODE': 'test-code',
        }), TestClient(create_app()) as client:
            self.assertEqual(client.get('/api/admin/presets').status_code, 401)
            self.assertEqual(client.post('/api/auth/setup', json={
                'email': 'owner@example.test', 'password': 'example-password', 'setup_code': 'test-code',
            }).status_code, 200)
            initial = client.get('/api/admin/presets').json()
            self.assertEqual(len(initial['draft']), 3)
            self.assertEqual(initial['published'], [])
            original = initial['draft'][0]
            result = client.post('/api/admin/presets', json={'questions': [
                original, {'question': 'What are your opening hours?'},
            ]})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()['draft'][0], original)
            self.assertEqual(result.json()['draft'][1]['question'], 'What are your opening hours?')
            self.assertEqual(result.json()['published'], [])
            self.assertEqual(client.get('/api/chat/status').json()['presets'], [])
