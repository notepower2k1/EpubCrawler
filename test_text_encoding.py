"""Keep Vietnamese text intact across HTTP decoding and legacy sources."""
import unittest
from unittest.mock import patch

import requests

from web_to_epub import decode_http_html, fetch_page_html


class TextEncodingTests(unittest.TestCase):
    def response(self, content, content_type="text/html"):
        response = requests.Response()
        response.status_code = 200
        response._content = content
        response.headers["Content-Type"] = content_type
        response.encoding = "ISO-8859-1"
        return response

    def test_vietnamese_utf8_ignores_incorrect_http_encoding(self):
        html = "<p>Tiếng Việt: Đặng Thượng Chi Đào — ‘Nguyệt minh thiên lý’.</p>"
        response = self.response(html.encode("utf-8"), "text/html; charset=ISO-8859-1")
        self.assertEqual(decode_http_html(response), html)
        with patch("web_to_epub.requests.get", return_value=response):
            self.assertEqual(fetch_page_html("https://story.test/chapter-1"), html)

    def test_utf8_bom_and_combining_accents(self):
        html = "<p>Chương: Tiếng Việt</p>"
        self.assertEqual(decode_http_html(self.response(html.encode("utf-8-sig"))), html)

    def test_legacy_http_charset(self):
        html = "<p>Tiếng Việt: Đặng Thượng Chi Đào</p>"
        response = self.response(html.encode("cp1258", errors="xmlcharrefreplace"), "text/html; charset=windows-1258")
        self.assertEqual(decode_http_html(response), response.content.decode("cp1258"))

    def test_legacy_meta_charset(self):
        html = '<meta charset="windows-1251"><p>Глава первая</p>'
        response = self.response(html.encode("cp1251"))
        self.assertEqual(decode_http_html(response), html)


if __name__ == "__main__":
    unittest.main()
