"""C3 same-origin resources must not expose repository files."""
import http.client
import json
from control_test_client import business_state
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from server import World, create_server
from unittest.mock import patch as random_patch


def setUpModule():
    """Keep legacy scenarios deterministic; automatic fire is tested separately."""
    no_spontaneous_fire = random_patch("server.random.random", return_value=1.0)
    no_spontaneous_fire.start()
    unittest.addModuleCleanup(no_spontaneous_fire.stop)



class StaticResourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = World()
        cls.initial = cls.world.snapshot()
        cls.server = create_server('127.0.0.1', 0, cls.world)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        self.addCleanup(self.conn.close)

    def request(self, path, method='GET', body=None):
        self.conn.request(method, path, body)
        response = self.conn.getresponse()
        return response.status, dict(response.getheaders()), response.read()

    def test_resources_and_head(self):
        root = Path(__file__).resolve().parents[1] / 'static'
        resources = {'/': ('index.html', 'text/html'), '/index.html': ('index.html', 'text/html'),
                     '/style.css': ('style.css', 'text/css'), '/app.js': ('app.js', 'text/javascript')}
        for url, (filename, mime) in resources.items():
            with self.subTest(url=url):
                status, headers, body = self.request(url + '?v=c3')
                self.assertEqual(status, 200)
                self.assertEqual(body, (root / filename).read_bytes())
                self.assertEqual(headers['Content-Type'], mime + '; charset=utf-8')
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
                self.assertEqual(int(headers['Content-Length']), len(body))
                code, head_headers, head_body = self.request(url, 'HEAD')
                self.assertEqual(code, 200)
                self.assertEqual(head_body, b'')
                self.assertEqual(head_headers['Content-Length'], headers['Content-Length'])

    def test_private_paths_remain_json_404(self):
        for url in ('/server.py', '/.git/config', '/tests/test_server.py', '/docs/API_CONTRACT.md',
                    '/../server.py', '/%2e%2e/server.py', '/static/', '/static/app.js',
                    '/style.css/../server.py', '/%73tyle.css', '/index.html%00'):
            status, _, body = self.request(url)
            self.assertEqual(status, 404, url)
            self.assertFalse(json.loads(body)['ok'])

    def test_write_methods_are_405(self):
        for method in ('POST', 'PUT', 'BREW'):
            for url in ('/', '/index.html', '/style.css', '/app.js'):
                status, _, body = self.request(url, method, b'{}')
                self.assertEqual(status, 405, (url, method))
                self.assertFalse(json.loads(body)['ok'])

    def test_body_validation_precedes_file_read(self):
        status, _, body = self.request('/style.css', 'GET', b'x' * 65537)
        self.assertEqual(status, 413)
        self.assertFalse(json.loads(body)['ok'])

    def test_keepalive_and_state_unchanged(self):
        self.assertEqual(self.request('/', body=b'ignored body')[0], 200)
        self.assertEqual(self.request('/app.js')[0], 200)
        status, _, body = self.request('/api/state')
        self.assertEqual(status, 200)
        self.assertEqual(business_state(json.loads(body)), self.initial)
        self.assertEqual(self.world.snapshot(), self.initial)

    def test_missing_file_returns_json_404(self):
        with patch.object(Path, 'read_bytes', side_effect=FileNotFoundError):
            status, _, body = self.request('/style.css')
        self.assertEqual(status, 404)
        self.assertFalse(json.loads(body)['ok'])
