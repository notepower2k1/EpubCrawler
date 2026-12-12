"""Check GitHub releases and retrieve a verified Windows installer on request."""

import hashlib
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import requests


REPOSITORY = "notepower2k1/WebToEpub"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases"
LATEST_RELEASE_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
MAX_INSTALLER_BYTES = 512 * 1024 * 1024
_TIMEOUT = (5, 20)
_ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
_SEMVER = re.compile(
    r"v?(?P<version>(?P<core>(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2})"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)"
)
_DIGEST = re.compile(r"sha256:([0-9a-fA-F]{64})")


class UpdateError(RuntimeError):
    """A release check or installer download failed."""


def _parse_version(value):
    if not isinstance(value, str) or len(value) > 128:
        raise UpdateError("Invalid semantic version.")
    match = _SEMVER.fullmatch(value)
    if not match:
        raise UpdateError("Invalid semantic version.")
    pre = []
    for part in match["pre"].split(".") if match["pre"] else ():
        if part.isdigit():
            if len(part) > 1 and part.startswith("0"):
                raise UpdateError("Invalid semantic version.")
            pre.append((0, int(part)))
        else:
            pre.append((1, part))
    core = tuple(map(int, match["core"].split(".")))
    return match["version"], (core, not pre, tuple(pre))


def _latest_release():
    with requests.get(
        LATEST_RELEASE_API, headers={"Accept": "application/vnd.github+json"},
        timeout=_TIMEOUT, allow_redirects=False,
    ) as response:
        _require_ok(response)
        release = response.json()
    if not isinstance(release, dict):
        raise UpdateError("Invalid GitHub release data.")
    if release.get("draft") or release.get("prerelease"):
        raise UpdateError("GitHub did not return a stable release.")
    return release


def _require_ok(response):
    if response.status_code != 200:
        raise UpdateError(f"GitHub returned HTTP {response.status_code}.")


def _installer_asset(release, version):
    name = f"EpubCrawler-Setup-{version}.exe"
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None
    matches = [asset for asset in assets if isinstance(asset, dict) and asset.get("name") == name]
    if len(matches) != 1:
        return None
    asset = matches[0]
    url = f"{RELEASES_URL}/download/{release['tag_name']}/{name}"
    size = asset.get("size")
    digest = asset.get("digest")
    if (
        asset.get("browser_download_url") not in (url, url.replace("+", "%2B"))
        or asset.get("state", "uploaded") != "uploaded"
        or type(size) is not int
        or not 0 < size <= MAX_INSTALLER_BYTES
        or not isinstance(digest, str)
    ):
        return None
    match = _DIGEST.fullmatch(digest)
    if match:
        return name, asset["browser_download_url"], size, match[1].lower()
    return None


def _check_release(version):
    _, current = _parse_version(version)
    release = _latest_release()
    latest, precedence = _parse_version(release.get("tag_name"))
    available = precedence > current
    asset = _installer_asset(release, latest) if available else None
    return {
        "available": available,
        "version": latest,
        "url": f"{RELEASES_URL}/tag/{release['tag_name']}",
        "can_install": asset is not None,
    }, asset


def check_update(version):
    """Return release status for the installed SemVer, with a safe fallback on errors.

    The URL points to the release page. can_install describes asset eligibility.
    """
    try:
        status, _ = _check_release(version)
    except (requests.RequestException, UpdateError, ValueError):
        return {"available": False, "version": None, "url": None, "can_install": False}
    return status


def _redirect_target(response):
    url = response.headers.get("Location", "")
    if not url or re.search(r"[\x00-\x20\x7f\\#]", url):
        raise UpdateError("Unexpected GitHub installer redirect.")
    try:
        target = urlsplit(url)
    except ValueError as exc:
        raise UpdateError("Unexpected GitHub installer redirect.") from exc
    if target.scheme != "https" or target.netloc not in _ASSET_HOSTS or target.path in ("", "/"):
        raise UpdateError("Unexpected GitHub installer redirect.")
    return url


def _save_installer(response, destination, expected_size, expected_digest):
    _require_ok(response)
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise UpdateError("Installer response uses unexpected content encoding.")
    length = response.headers.get("Content-Length")
    if length is not None and length != str(expected_size):
        raise UpdateError("Installer Content-Length does not match the release size.")

    digest = hashlib.sha256()
    size = 0
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False) as temporary:
            temporary_path = Path(temporary.name)
            for chunk in response.iter_content(chunk_size=64 * 1024):
                size += len(chunk)
                if size > expected_size:
                    raise UpdateError("Installer exceeds the release size.")
                digest.update(chunk)
                temporary.write(chunk)
        if size != expected_size:
            raise UpdateError("Installer size does not match the release size.")
        if digest.hexdigest() != expected_digest:
            raise UpdateError("Installer SHA-256 does not match the GitHub release digest.")
        temporary_path.replace(destination)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return destination


def download_update(version, directory: Path) -> Path:
    """Recheck against the installed SemVer and save the verified installer."""
    try:
        _, asset = _check_release(version)
        if asset is None:
            raise UpdateError("No newer release with a verifiable installer is available.")
        name, url, size, digest = asset
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / name
        options = {
            "stream": True, "timeout": _TIMEOUT, "allow_redirects": False,
            "headers": {"Accept-Encoding": "identity"},
        }
        with requests.get(url, **options) as response:
            if response.status_code not in (301, 302, 303, 307, 308):
                return _save_installer(response, destination, size, digest)
            redirect = _redirect_target(response)
        with requests.get(redirect, **options) as response:
            return _save_installer(response, destination, size, digest)
    except (requests.RequestException, ValueError) as exc:
        raise UpdateError("Could not retrieve the GitHub release or installer.") from exc
