"""AI entry point must not break the ordinary server or its static bundle."""
import http.client
import json
import re
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import ai_server
import server


class AIEntryPointTests(unittest.TestCase):
    def setUp(self):
        self.normal = server.create_server(port=0)
        self.ai = ai_server.create_server(port=0, classifier=lambda _: 'status')
        self.before = [item.snapshot() for item in (self.normal, self.ai)]
        for item in (self.normal, self.ai):
            threading.Thread(target=item.serve_forever, daemon=True).start()
            self.addCleanup(item.server_close)
            self.addCleanup(item.shutdown)

    def request(self, service, path, method='GET'):
        conn = http.client.HTTPConnection('127.0.0.1', service.server_port, timeout=5)
        try:
            conn.request(method, path)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def assert_assets_load(self, service, body):
        paths = re.findall(r'(?:src|href)="(/[^"#?]+)"', body.decode())
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(asset=path):
                self.assertEqual(self.request(service, path)[0], 200)

    def test_normal_server_has_only_working_original_controls_and_assets(self):
        for url in ('/', '/index.html'):
            status, _, body = self.request(self.normal, url)
            self.assertEqual(status, 200)
            self.assertNotIn(b'assistantForm', body)
            self.assertNotIn(b'/assistant.js', body)
            self.assert_assets_load(self.normal, body)
        self.assertEqual(self.before[0], self.normal.snapshot())

    def test_ai_pages_aliases_assets_and_head_are_consistent(self):
        first = None
        for url in ('/', '/index.html'):
            status, headers, body = self.request(self.ai, url + '?check=1')
            self.assertEqual(status, 200)
            self.assertIn(b'assistantForm', body)
            self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(int(headers['Content-Length']), len(body))
            code, head, empty = self.request(self.ai, url, 'HEAD')
            self.assertEqual(code, 200)
            self.assertEqual(empty, b'')
            self.assertEqual(head['Content-Length'], headers['Content-Length'])
            self.assert_assets_load(self.ai, body)
            if first is None:
                first = body
            self.assertEqual(body, first)
        self.assertEqual(self.before[1], self.ai.snapshot())

    def test_missing_ai_page_has_safe_json_and_head_response(self):
        with patch.object(Path, 'read_bytes', side_effect=FileNotFoundError):
            status, headers, body = self.request(self.ai, '/')
            code, head, empty = self.request(self.ai, '/index.html', 'HEAD')
        self.assertEqual(status, 404)
        self.assertFalse(json.loads(body)['ok'])
        self.assertEqual(code, 404)
        self.assertEqual(empty, b'')
        self.assertEqual(head['Content-Length'], headers['Content-Length'])

    def test_ai_assets_do_not_expose_filesystem_paths(self):
        for service in (self.normal, self.ai):
            for path in ('/ai.html', '/ai_server.py', '/.git/config', '/evidence/', '/tests/test_ai_entrypoints.py'):
                with self.subTest(path=path):
                    status, _, body = self.request(service, path)
                    self.assertEqual(status, 404)
                    self.assertFalse(json.loads(body)['ok'])


if __name__ == '__main__':
    unittest.main()
