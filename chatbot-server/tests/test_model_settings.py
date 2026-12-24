import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from main import create_app


class ModelSettingsTests(unittest.TestCase):
    def test_owner_can_save_independent_models_without_exposing_credentials(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': directory, 'OWNCHAT_SETUP_CODE': 'test-code',
        }), TestClient(create_app()) as client:
            self.assertEqual(client.get('/api/admin/models').status_code, 401)
            self.assertEqual(client.post('/api/auth/setup', json={
                'email': 'owner@example.test', 'password': 'example-password', 'setup_code': 'test-code',
            }).status_code, 200)
            self.assertIsNone(client.get('/api/admin/models').json()['chat'])
            response = client.post('/api/admin/models', json={
                'kind': 'chat', 'provider': 'google', 'model': 'gemini-3.5-flash-lite', 'api_key': 'dummy-key',
            })
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()['chat']['api_key_set'])
            self.assertNotIn('dummy-key', response.text)
            self.assertIsNone(response.json()['embedding'])
            result = client.post('/api/admin/models', json={
                'kind': 'embedding', 'provider': 'ollama', 'model': 'nomic-embed-text',
            })
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()['chat']['provider'], 'google')
            self.assertEqual(result.json()['embedding']['provider'], 'ollama')

    def test_optional_cohere_chat_rejects_unsupported_output_token_limit(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': directory, 'OWNCHAT_SETUP_CODE': 'test-code',
        }), patch('services.model_service.find_spec', return_value=object()), TestClient(create_app()) as client:
            self.assertEqual(client.post('/api/auth/setup', json={
                'email': 'owner@example.test', 'password': 'example-password', 'setup_code': 'test-code',
            }).status_code, 200)
            cohere = next(provider for provider in client.get('/api/admin/models').json()['providers']['chat']
                          if provider['id'] == 'cohere')
            self.assertNotIn('max_tokens', cohere['parameters'])
            payload = {'kind': 'chat', 'provider': 'cohere', 'model': 'command-r', 'api_key': 'dummy-key'}
            self.assertEqual(client.post('/api/admin/models', json=dict(payload, parameters={'max_tokens': 128})).status_code, 422)
            self.assertEqual(client.post('/api/admin/models', json=dict(payload, parameters={'temperature': 0.5})).status_code, 200)
