"""Tests against a real PostgreSQL.

DATABASE_URL=postgresql://... python -m unittest
"""

import http.client
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from unittest import mock
from urllib.parse import urlencode

import main


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        with main.connect() as conn:
            conn.execute("DROP TABLE IF EXISTS messages")
        main.create_table()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            conn.request(method, path, body, headers or {})
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    def send(self, name, message):
        return self.request("POST", "/", urlencode({"name": name, "message": message}))[0]

    def test_pods_that_start_together_create_the_table(self):
        with main.connect() as conn:
            conn.execute("DROP TABLE messages")
        with ThreadPoolExecutor(8) as pool:
            for result in [pool.submit(main.create_table) for _ in range(8)]:
                result.result()

    def test_message_is_saved_and_escaped(self):
        self.assertEqual(self.send("<b>Ana</b>", "<script>alert('x')</script> '); DROP TABLE messages; --"), 303)
        status, page = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("&lt;b&gt;Ana&lt;/b&gt;", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("DROP TABLE messages", page)
        self.assertNotIn("<script>", page)

    def test_limits(self):
        self.assertEqual(self.send("Ana", "😀" * 140), 303)
        self.assertEqual(self.send("Ana", "x" * 141), 400)
        self.assertEqual(self.send("x" * 41, "hello"), 400)
        self.assertEqual(self.send(" ", "hello"), 400)
        self.assertEqual(self.send("Ana", "nul \0 character"), 303)
        self.assertEqual(self.request("POST", "/", "x" * 5000)[0], 413)
        self.assertEqual(self.request("POST", "/", iter([b"x"]), {"Transfer-Encoding": "chunked"})[0], 411)
        self.assertEqual(self.request("POST", "/other", "x")[0], 404)

    def test_shows_20_and_keeps_200_messages(self):
        with main.connect() as conn:
            conn.execute(
                "INSERT INTO messages (name, message) SELECT 'Ana', 'old ' || n FROM generate_series(1, 205) AS n"
            )
        self.send("Ana", "newest")
        page = self.request("GET", "/")[1]
        self.assertEqual(page.count("<li>"), 20)
        self.assertLess(page.index("newest"), page.index("old 205"))
        with main.connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM messages").fetchone()[0], 200)

    def test_metrics(self):
        self.send("Ana", "hello")
        self.request("GET", "/some/scanner/path")
        metrics = self.request("GET", "/metrics")[1]
        self.assertIn("example_app_messages 1.0", metrics)
        self.assertIn("example_app_database_up 1.0", metrics)
        self.assertIn('example_app_request_duration_seconds_count{method="POST",path="/"}', metrics)
        self.assertIn('path="other"', metrics)
        self.assertNotIn("scanner", metrics)

    def test_without_a_database(self):
        with mock.patch.object(main, "DATABASE_URL", "postgresql://app@127.0.0.1:1/app"):
            self.assertEqual(self.request("GET", "/healthz")[0], 200)
            self.assertEqual(self.request("GET", "/readyz")[0], 503)
            self.assertEqual(self.request("GET", "/")[0], 503)
            self.assertIn("example_app_database_up 0.0", self.request("GET", "/metrics")[1])
        self.assertEqual(self.request("GET", "/readyz")[0], 200)


if __name__ == "__main__":
    unittest.main()
