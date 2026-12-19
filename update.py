"""Run by START.bat before the overlay: if GitHub has a newer release, download it over this folder. Offline or any error: skip."""
import json
import subprocess
import sys
import urllib.request
import zipfile
from io import BytesIO
from pathlib import Path

HERE = Path(__file__).parent
API = "https://api.github.com/repos/karyaboyraz/dota-shop-advisor/releases/latest"
STATE = HERE / "run" / "release.json"
KEEP = {"START.bat", "INSTALL.bat"}  # START.bat is running right now


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "dota-shop-advisor"}), timeout=15).read()


def main():
    asset = next(a for a in json.loads(get(API))["assets"] if a["name"] == "dota-shop-advisor.zip")
    seen = json.loads(STATE.read_text()) if STATE.exists() else {}
    STATE.parent.mkdir(exist_ok=True)
    if not seen:  # first run: this folder came from the latest ZIP
        STATE.write_text(json.dumps(asset["updated_at"]))
        return
    if seen == asset["updated_at"]:
        return
    print("Updating Dota Shop Advisor...")
    old = (HERE / "requirements.txt").read_bytes()
    with zipfile.ZipFile(BytesIO(get(asset["browser_download_url"]))) as z:
        for n in z.namelist():
            if n not in KEEP and not n.endswith("/"):
                z.extract(n, HERE)
    if (HERE / "requirements.txt").read_bytes() != old:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(HERE / "requirements.txt")], check=True)
    STATE.write_text(json.dumps(asset["updated_at"]))


try:
    main()
except Exception:
    pass
