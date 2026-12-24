import os
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from main import create_app
from services import knowledge_service


class KnowledgeTests(unittest.TestCase):
    def test_owner_can_manage_documents_without_publishing(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'OWNCHAT_DATA_DIR': directory, 'OWNCHAT_SETUP_CODE': 'test-code',
        }), TestClient(create_app()) as client:
            self.assertEqual(client.get('/api/admin/knowledge').status_code, 401)
            self.assertEqual(client.post('/api/auth/setup', json={
                'email': 'owner@example.test', 'password': 'example-password', 'setup_code': 'test-code',
            }).status_code, 200)
            initial = client.get('/api/admin/knowledge').json()
            self.assertEqual(initial['sources'], [])
            self.assertIsNone(initial['setup']['active_version'])
            result = client.post('/api/admin/knowledge/files', files={'file': ('notes.txt', b'OwnChat notes')})
            self.assertEqual(result.status_code, 200)
            source_id = result.json()['id']
            self.assertEqual(client.put(f'/api/admin/knowledge/files/{source_id}', files={
                'file': ('new.txt', b'Updated notes'),
            }).status_code, 200)
            self.assertEqual(client.get('/api/admin/knowledge').json()['sources'][0]['name'], 'new.txt')
            self.assertEqual(client.delete(f'/api/admin/knowledge/sources/{source_id}').status_code, 200)
            self.assertEqual(client.get('/api/admin/knowledge').json()['sources'], [])


    def test_webpage_revalidates_redirect_and_dials_the_resolved_public_ip(self):
        public = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.215.14', 80))]
        private = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 80))]
        response = Mock(status=302)
        response.getheader.return_value = 'http://private.example.test/internal'
        connection = Mock()
        connection.getresponse.return_value = response
        connection.connect.side_effect = lambda: connection._create_connection(('public.example.test', 80), 10)
        with patch('services.knowledge_service.socket.getaddrinfo', side_effect=[public, private]), \
                patch('services.knowledge_service.socket.create_connection') as dial, \
                patch('services.knowledge_service.http.client.HTTPConnection', return_value=connection) as http:
            with self.assertRaises(knowledge_service.KnowledgeError):
                knowledge_service.fetch_public_html('http://public.example.test/')
            dial.assert_called_once_with(('93.184.215.14', 80), 10, None)
            http.assert_called_once()

    def test_webpage_preserves_text_in_its_declared_charset(self):
        public = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.215.14', 80))]
        response = Mock(status=200)
        response.getheader.return_value = 'text/html; charset="Big5"'
        response.read.return_value = '<html><body>繁體中文</body></html>'.encode('big5')
        connection = Mock()
        connection.getresponse.return_value = response
        with patch('services.knowledge_service.socket.getaddrinfo', return_value=public), \
                patch('services.knowledge_service.http.client.HTTPConnection', return_value=connection):
            self.assertIn('繁體中文', knowledge_service.fetch_public_html('http://public.example.test/'))
