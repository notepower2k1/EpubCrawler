"""Offline tests for release checks and verified installer downloads."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

import updater


NAME = "EpubCrawler-Setup-1.10.0.exe"
TAG = "v1.10.0"
ASSET_URL = f"{updater.RELEASES_URL}/download/{TAG}/{NAME}"
CDN_URL = "https://release-assets.githubusercontent.com/github-production-release-asset/123/file?sig=test"
INSTALLER = b"mock installer"


def release_response(**asset_fields):
    asset = {
        "name": NAME,
        "browser_download_url": ASSET_URL,
        "size": len(INSTALLER),
        "digest": "sha256:" + hashlib.sha256(INSTALLER).hexdigest(),
        "state": "uploaded",
    }
    asset.update(asset_fields)
    response = mock_response()
    response.json.return_value = {"tag_name": TAG, "assets": [asset]}
    return response


def mock_response(status_code=200, headers=None, chunks=()):
    response = MagicMock(spec=requests.Response)
    response.__enter__.return_value = response
    response.status_code = status_code
    response.headers = headers or {}
    response.iter_content.return_value = iter(chunks)
    return response


class UpdaterTests(unittest.TestCase):
    @patch("updater.requests.get")
    def test_check_is_metadata_only_and_json_serializable(self, get):
        get.return_value = release_response()
        result = updater.check_update("1.9.0")
        self.assertEqual(json.loads(json.dumps(result)), {
            "available": True,
            "version": "1.10.0",
            "url": f"{updater.RELEASES_URL}/tag/{TAG}",
            "can_install": True,
        })
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.args, (updater.LATEST_RELEASE_API,))
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    @patch("updater.requests.get")
    def test_semver_precedence(self, get):
        get.return_value = release_response()
        for current, available in (
            ("1.10.0-rc.2", True),
            ("v1.10.0+local", False),
            ("2.0.0", False),
        ):
            with self.subTest(current=current):
                self.assertEqual(updater.check_update(current)["available"], available)
        get.return_value.json.return_value = {"tag_name": "1.10.0-rc.10"}
        self.assertTrue(updater.check_update("1.10.0-rc.2")["available"])
        self.assertFalse(updater.check_update("1.10.0-rc.11")["available"])

    @patch("updater.requests.get")
    def test_bad_metadata_disables_download_but_keeps_release_available(self, get):
        for fields in (
            {"digest": None}, {"digest": "sha256:xyz"},
            {"size": 0}, {"size": True}, {"size": updater.MAX_INSTALLER_BYTES + 1},
            {"name": NAME.lower()}, {"state": "new"},
            {"browser_download_url": ASSET_URL + "?extra=1"},
            {"browser_download_url": ASSET_URL.replace("github.com", "github.com.evil.test")},
            {"browser_download_url": ASSET_URL.replace("/WebToEpub/", "/other/")},
        ):
            with self.subTest(fields=fields), tempfile.TemporaryDirectory() as root:
                get.reset_mock()
                get.return_value = release_response(**fields)
                result = updater.check_update("1.0.0")
                self.assertTrue(result["available"])
                self.assertFalse(result["can_install"])
                with self.assertRaises(updater.UpdateError):
                    updater.download_update("1.0.0", Path(root))
                self.assertEqual(get.call_count, 2)
                self.assertEqual(list(Path(root).iterdir()), [])

    @patch("updater.requests.get")
    def test_bad_version_network_error_and_api_redirect_fail_closed(self, get):
        self.assertFalse(updater.check_update("1.0")["available"])
        get.assert_not_called()
        get.side_effect = requests.Timeout
        self.assertIsNone(updater.check_update("1.0.0")["version"])
        with self.assertRaises(updater.UpdateError):
            updater.download_update("1.0.0", Path("unused"))
        get.side_effect = None
        get.return_value = mock_response(302, {"Location": "https://evil.test/"})
        self.assertIsNone(updater.check_update("1.0.0")["url"])
        get.return_value.json.assert_not_called()

    @patch("updater.requests.get")
    def test_download_rechecks_and_streams_verified_redirected_asset(self, get):
        body = mock_response(
            headers={"Content-Length": str(len(INSTALLER))},
            chunks=[INSTALLER[:3], INSTALLER[3:]],
        )
        get.side_effect = [release_response(), release_response(),
                           mock_response(302, {"Location": CDN_URL}), body]
        self.assertTrue(updater.check_update("1.0.0")["can_install"])
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "installers"
            output = updater.download_update("1.0.0", directory)
            self.assertEqual(output, directory / NAME)
            self.assertEqual(output.read_bytes(), INSTALLER)
            self.assertEqual(list(directory.iterdir()), [output])
        self.assertEqual([call.args[0] for call in get.call_args_list], [
            updater.LATEST_RELEASE_API, updater.LATEST_RELEASE_API, ASSET_URL, CDN_URL,
        ])
        for call in get.call_args_list[2:]:
            self.assertTrue(call.kwargs["stream"])
            self.assertFalse(call.kwargs["allow_redirects"])
        body.iter_content.assert_called_once_with(chunk_size=64 * 1024)

    @patch("updater.requests.get")
    def test_download_uses_fresh_metadata(self, get):
        get.side_effect = [release_response(), release_response(digest=None)]
        self.assertTrue(updater.check_update("1.0.0")["can_install"])
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(updater.UpdateError):
                updater.download_update("1.0.0", Path(root))
        self.assertEqual(get.call_count, 2)

    @patch("updater.requests.get")
    def test_untrusted_redirect_is_never_requested(self, get):
        for url in (
            "//release-assets.githubusercontent.com/file",
            "http://release-assets.githubusercontent.com/file",
            "https://release-assets.githubusercontent.com.evil.test/file",
            "https://user@release-assets.githubusercontent.com/file",
            "https://release-assets.githubusercontent.com:443/file",
        ):
            with self.subTest(url=url), tempfile.TemporaryDirectory() as root:
                get.reset_mock()
                get.side_effect = [release_response(), mock_response(302, {"Location": url})]
                with self.assertRaises(updater.UpdateError):
                    updater.download_update("1.0.0", Path(root))
                self.assertEqual(get.call_count, 2)

    @patch("updater.requests.get")
    def test_failed_verification_leaves_no_partial_and_preserves_existing_file(self, get):
        for body, message in (
            (mock_response(chunks=[b"X" * len(INSTALLER)]), "SHA-256"),
            (mock_response(chunks=[INSTALLER[:-1]]), "size"),
            (mock_response(chunks=[INSTALLER, b"x"]), "exceeds"),
            (mock_response(headers={"Content-Length": "1"}), "Content-Length"),
            (mock_response(headers={"Content-Encoding": "gzip"}), "content encoding"),
        ):
            with self.subTest(message=message), tempfile.TemporaryDirectory() as root:
                directory = Path(root)
                existing = directory / NAME
                existing.write_bytes(b"existing file")
                get.side_effect = [release_response(), body]
                with self.assertRaisesRegex(updater.UpdateError, message):
                    updater.download_update("1.0.0", directory)
                self.assertEqual(list(directory.iterdir()), [existing])
                self.assertEqual(existing.read_bytes(), b"existing file")

    @patch("updater.requests.get")
    def test_interrupted_stream_removes_partial_file(self, get):
        def interrupted_chunks():
            yield INSTALLER[:3]
            raise requests.exceptions.ChunkedEncodingError

        body = mock_response()
        body.iter_content.return_value = interrupted_chunks()
        get.side_effect = [release_response(), body]
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            with self.assertRaises(updater.UpdateError):
                updater.download_update("1.0.0", directory)
            self.assertEqual(list(directory.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
