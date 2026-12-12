"""Local setup and release checks. No automatic execution of downloaded files."""
import json
import sys
import threading
from flask import jsonify, render_template_string, request
from updater import check_update, download_update, UpdateError


def register_setup(app, state):
    base = state["BASE_DIR"]
    version = json.loads((base / "extension/manifest.json").read_text(encoding="utf-8"))["version"]
    auto = state["DATA_DIR"] / ".auto-update"
    latest = {}

    def check():
        result = check_update(version)
        result["can_install"] &= sys.platform == "win32"
        latest.update(result)
        return result

    if auto.is_file():
        threading.Thread(target=check, daemon=True).start()

    @app.get("/setup")
    def setup():
        from desktop import connected
        browser = ("Đã kết nối với trình duyệt tải truyện." if connected() else
                   "Chưa kết nối. Hãy mở trình duyệt tải truyện từ khay hệ thống hoặc chạy start_chrome_cdp.bat trên Windows.")
        message = ("Có phiên bản mới " + latest["version"] if latest.get("available") else "")
        return render_template_string((base / "setup.html").read_text(encoding="utf-8"),
            extension=base / "extension", version=version, data=state["DATA_DIR"], auto=auto.is_file(),
            browser=browser, status=message)

    @app.post("/api/update/preferences")
    def preferences():
        if request.json.get("auto") is True:
            auto.touch()
        else:
            auto.unlink(missing_ok=True)
        return jsonify(auto=auto.exists())

    @app.post("/api/update/check")
    def release():
        return jsonify(check())

    @app.post("/api/update/download")
    def download():
        if sys.platform != "win32":
            return jsonify(error="Hãy tải phiên bản cho hệ điều hành của bạn trên GitHub."), 400
        try:
            return jsonify(path=str(download_update(version, state["DATA_DIR"] / "updates")))
        except (UpdateError, OSError):
            return jsonify(error="Chưa tải hoặc xác minh được bộ cài. Hãy kiểm tra bản phát hành trên GitHub."), 400
