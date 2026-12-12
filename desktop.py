"""Local desktop entry point. Start in the tray or run --headless for automation."""
import json
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from urllib.request import urlopen

BASE = Path(__file__).resolve().parent
HOME = Path.home()
ORIGIN = "http://localhost:5000"


def data_home():
    if "WEBTOEPUB_DATA_DIR" in os.environ:
        return Path(os.environ["WEBTOEPUB_DATA_DIR"]).expanduser().resolve()
    if not getattr(sys, "frozen", False):
        return BASE
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "EpubCrawler"
    if sys.platform == "darwin":
        return HOME / "Library/Application Support/EpubCrawler"
    return Path(os.getenv("XDG_DATA_HOME", HOME / ".local/share")) / "epubcrawler"


def find_browser():
    if os.getenv("EPUBCRAWLER_BROWSER"):
        return Path(os.environ["EPUBCRAWLER_BROWSER"])
    if sys.platform == "win32":
        for browser in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                path = Path(os.getenv(var, "")) / browser
                if path.is_file():
                    return path
    if sys.platform == "darwin":
        for app in ("Microsoft Edge", "Google Chrome", "Chromium"):
            path = Path(f"/Applications/{app}.app/Contents/MacOS/{app}")
            if path.is_file():
                return path
    for name in ("microsoft-edge", "microsoft-edge-stable", "google-chrome", "chromium", "chromium-browser"):
        if shutil.which(name):
            return Path(shutil.which(name))


def open_path(path):
    if sys.platform == "win32":
        os.startfile(str(path))
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


def connected():
    try:
        with urlopen("http://127.0.0.1:9222/json/version", timeout=1) as response:
            return bool(json.load(response).get("webSocketDebuggerUrl"))
    except (OSError, ValueError):
        return False


def start_browser(browser, data, page="/dashboard"):
    if not browser or not browser.is_file():
        webbrowser.open(ORIGIN + "/setup")
        return
    profile = data / "browser"
    if sys.platform == "win32" and browser.name.lower() == "msedge.exe":
        profile = Path(os.environ["LOCALAPPDATA"]) / "WebNovelCrawler/edge-cdp-profile"
    subprocess.Popen([str(browser), "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=9222",
                      f"--user-data-dir={profile}", "--no-first-run", ORIGIN + page])


def main():
    data = data_home()
    data.mkdir(parents=True, exist_ok=True)
    os.environ["WEBTOEPUB_DATA_DIR"] = str(data)
    if sys.stdout is None or sys.stderr is None:
        sys.stderr = sys.stdout = (data / "desktop.log").open("a", encoding="utf-8", buffering=1)
    browser = find_browser()
    if browser:
        os.environ["EPUBCRAWLER_BROWSER"] = str(browser)
    if "--self-test" in sys.argv:
        import server
        from playwright.sync_api import sync_playwright
        from web_to_epub import browser_options
        client = server.app.test_client()
        for page in ["/dashboard", "/library.js", "/dashboard.js", "/reader.js", "/setup", "/api/books"]:
            if client.get(page).status_code != 200:
                raise RuntimeError(page)
        with sync_playwright() as playwright:
            instance = playwright.chromium.launch(headless=True, **browser_options())
            instance.new_page().set_content("<p>EpubCrawler</p>")
            instance.close()
        from tempfile import TemporaryDirectory
        from web_to_epub import create_output_multi
        with TemporaryDirectory() as folder:
            path = Path(folder) / "smoke.epub"
            create_output_multi("Thử sách", [("Chương 1", "<p>Tiếng Việt</p>", "")], str(path))
            from import_api import inspect_epub
            metadata, count = inspect_epub(path, "test")
            if not count or metadata["book_title"] != "Thử sách":
                raise RuntimeError("EPUB roundtrip failed")
        if sys.platform == "win32":
            import pystray
            from PIL import Image
            pystray.Icon("test", Image.open(BASE / "extension/icon128.png"))
        (data / "self-test.txt").write_text("OK", encoding="utf-8")
        return
    headless = "--headless" in sys.argv
    try:
        with urlopen(ORIGIN + "/api/health", timeout=1) as response:
            if json.load(response).get("application") == "EpubCrawler":
                if not headless:
                    webbrowser.open(ORIGIN + "/dashboard")
                return
    except (OSError, ValueError):
        pass
    from werkzeug.serving import make_server
    import server
    http = make_server("127.0.0.1", 5000, server.app, threaded=True)
    if headless:
        http.serve_forever()
        return
    threading.Thread(target=http.serve_forever, daemon=True).start()
    first = data / ".onboarded"
    page = "/dashboard" if first.exists() else "/setup"
    if connected():
        webbrowser.open(ORIGIN + page)
    else:
        start_browser(browser, data, page)
    first.touch()
    try:
        import pystray
        from PIL import Image
        def stop(icon):
            http.shutdown()
            icon.stop()

        def progress():
            current = next((key for key, job in list(server.jobs.items()) if job["status"] == "running"), "")
            webbrowser.open(ORIGIN + "/dashboard/" + current)
        item = pystray.MenuItem
        menu = pystray.Menu(
            item("Thư viện", lambda: webbrowser.open(ORIGIN + "/dashboard"), default=True),
            item("Mở trình duyệt tải truyện", lambda: start_browser(browser, data)),
            item("Xem tiến trình", progress),
            item("Thư mục sách", lambda: open_path(data / "output")),
            item("Thư mục tiện ích", lambda: open_path(BASE / "extension")),
            item("Thiết lập và cập nhật", lambda: webbrowser.open(ORIGIN + "/setup")),
            item("Thoát EpubCrawler", stop))
        icon = pystray.Icon("EpubCrawler", Image.open(BASE / "extension/icon128.png"), "EpubCrawler", menu)
        icon.run()
    except (ImportError, OSError, NotImplementedError):
        # Some Linux desktop environments have no system tray.
        threading.Event().wait()


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        try:
            main()
        except Exception:
            import traceback
            traceback.print_exc()
            sys.exit(1)
    else:
        main()
