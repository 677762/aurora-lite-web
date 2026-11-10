"""D11 启动参数测试：默认值、显式参数、非法端口、--help 与 Ctrl+C 清理。

只验证 main() 的解析与生命周期，不启动真实长期服务；真实动态端口语义由
create_server(host, 0) 的绑定测试覆盖。
"""

import contextlib
import io
import unittest
from unittest import mock

import server


class FakeServer:
    def __init__(self):
        self.server_address = ("127.0.0.1", 8000)
        self.served = False
        self.closed = False

    def serve_forever(self):
        self.served = True
        raise KeyboardInterrupt

    def server_close(self):
        self.closed = True


class StartupArgumentTests(unittest.TestCase):
    def run_main(self, argv):
        fake = FakeServer()
        with mock.patch.object(server, "create_server", return_value=fake) as create, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            code = server.main(argv)
        return code, fake, create

    def test_default_host_and_port(self):
        code, fake, create = self.run_main([])
        create.assert_called_once_with("127.0.0.1", 8000)
        self.assertEqual(code, 0)
        self.assertTrue(fake.served)
        self.assertTrue(fake.closed)

    def test_custom_host_and_port(self):
        code, fake, create = self.run_main(
            ["--host", "0.0.0.0", "--port", "9000"])
        create.assert_called_once_with("0.0.0.0", 9000)
        self.assertEqual(code, 0)
        self.assertTrue(fake.closed)

    def test_port_default_when_only_host_given(self):
        _, _, create = self.run_main(["--host", "0.0.0.0"])
        create.assert_called_once_with("0.0.0.0", 8000)

    def test_port_boundaries_accepted(self):
        for value in ("1", "65535"):
            _, _, create = self.run_main(["--port", value])
            create.assert_called_once_with("127.0.0.1", int(value))

    def test_invalid_ports_exit_nonzero_before_binding(self):
        for value in ("0", "65536", "-1", "abc", "1.5", "", " 8000"):
            fake = FakeServer()
            with mock.patch.object(server, "create_server", return_value=fake) as create, \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    server.main(["--port", value])
            self.assertNotEqual(raised.exception.code, 0, value)
            create.assert_not_called()

    def test_missing_values_and_unknown_options_exit_nonzero(self):
        cases = (["--port"], ["--host"], ["--bogus"], ["--port", "8000", "extra"])
        for argv in cases:
            fake = FakeServer()
            with mock.patch.object(server, "create_server", return_value=fake) as create, \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    server.main(argv)
            self.assertNotEqual(raised.exception.code, 0, argv)
            create.assert_not_called()

    def test_help_exits_zero_without_binding(self):
        fake = FakeServer()
        with mock.patch.object(server, "create_server", return_value=fake) as create, \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            with self.assertRaises(SystemExit) as raised:
                server.main(["--help"])
        self.assertEqual(raised.exception.code, 0)
        create.assert_not_called()
        self.assertIn("--host", stdout.getvalue())
        self.assertIn("--port", stdout.getvalue())

    def test_keyboard_interrupt_closes_server(self):
        code, fake, _ = self.run_main([])
        self.assertEqual(code, 0)
        self.assertTrue(fake.closed)

    def test_create_server_still_accepts_temp_port_zero(self):
        httpd = server.create_server("127.0.0.1", 0)
        try:
            self.assertGreater(httpd.server_address[1], 0)
        finally:
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
