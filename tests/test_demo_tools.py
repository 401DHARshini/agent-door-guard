import unittest
from unittest import mock

import demo_tools


class DemoToolsTest(unittest.TestCase):
    def test_fetch_url_returns_the_body_without_touching_the_network(self):
        with mock.patch("demo_tools.urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = b"hello"
            self.assertEqual(demo_tools.fetch_url("https://example.com"), "hello")
        urlopen.assert_called_once_with("https://example.com", timeout=5)

    def test_fetch_url_refuses_non_http_urls(self):
        with mock.patch("demo_tools.urllib.request.urlopen") as urlopen:
            for url in ["file:///etc/passwd", "ftp://example.com", "C:/Windows/win.ini"]:
                with self.assertRaises(ValueError):
                    demo_tools.fetch_url(url)
        urlopen.assert_not_called()

    def test_note_names_cannot_leave_the_notes_folder(self):
        for name in ["../policy.yaml", "..\\gateway.py", "sub/x.md", "", "C:/Windows/win.ini"]:
            with self.assertRaises(ValueError, msg=name):
                demo_tools.note_path(name)
        self.assertEqual(demo_tools.note_path("welcome.md").name, "welcome.md")


if __name__ == "__main__":
    unittest.main()
