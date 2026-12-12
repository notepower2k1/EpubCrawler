"""Build an app folder and optional per-user Windows installer."""
import json
import os
import sys
import subprocess
from pathlib import Path
from PIL import Image
import playwright

root = Path(__file__).resolve().parent
os.chdir(root)
version = json.loads(Path("extension/manifest.json").read_text(encoding="utf-8"))["version"]
Path("build").mkdir(exist_ok=True)
Image.open("extension/icon128.png").save("build/app.ico", sizes=[(n,n) for n in (16,32,48,128)])
cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
       "--additional-hooks-dir", str(Path(playwright.__file__).parent / "_impl/__pyinstaller"),
       "--collect-data", "playwright", "--hidden-import", "pystray._win32" if sys.platform == "win32" else "pystray._darwin" if sys.platform == "darwin" else "pystray._xorg",
       "--name", "EpubCrawler", "--specpath", str(root / "build"),
       "--icon", str(root / "build/app.ico"), "--collect-data", "playwright_stealth",
       "--hidden-import", "playwright.async_api", "--hidden-import", "playwright.sync_api",
       "--hidden-import", "lxml._elementpath", "--hidden-import", "bs4.builder._lxml",
       "--exclude-module", "tkinter", "--exclude-module", "numpy", "--exclude-module", "patchright"]
for file in ["extension", "sites_config.json", "setup.html"] + [
    f"{page}.{suffix}" for page in ("reader", "library", "editor", "dashboard") for suffix in ("html","js","css")]:
    cmd.extend(["--add-data", str(root / file) + os.pathsep + ("extension" if file=="extension" else ".")])
subprocess.run(cmd + [str(root / "desktop.py")], check=True)
if sys.platform == "win32":
    import shutil
    compiler = shutil.which("ISCC") or next((str(path) for path in (
        Path(os.environ["LOCALAPPDATA"]) / "Programs/Inno Setup 6/ISCC.exe",
        Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6/ISCC.exe") if path.is_file()), None)
    if compiler:
        subprocess.run([compiler, "/DAppVersion=" + version, "installer.iss"], check=True)
    else:
        print("Install Inno Setup 6 to also produce an installer.")
