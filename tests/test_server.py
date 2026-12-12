# SPDX-License-Identifier: GPL-3.0-or-later
import http.client
import threading
import unittest
from types import SimpleNamespace

from autorip.server import QuietServer, make_handler


class RequestProtectionTest(unittest.TestCase):
    """Fremde Webseiten dürfen den lokalen Dienst nicht steuern (CSRF / DNS-Rebinding)."""

    @classmethod
    def setUpClass(cls):
        app = SimpleNamespace(cfg={"host": "127.0.0.1"})
        cls.srv = QuietServer(("127.0.0.1", 0), make_handler(app))
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.port = cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def request(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_ui_is_served(self):
        self.assertEqual(self.request("GET", "/"), 200)

    def test_foreign_host_header_is_rejected(self):
        self.assertEqual(self.request("GET", "/", {"Host": "evil.example:8765"}), 403)

    def test_post_without_custom_header_is_rejected(self):
        self.assertEqual(self.request("POST", "/api/eject", {"Content-Type": "text/plain"}, b"{}"), 403)


if __name__ == "__main__":
    unittest.main()
