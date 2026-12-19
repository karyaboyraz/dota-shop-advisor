"""Counts how many people use the overlay, only for those who said yes in INSTALL.bat. Once a day it sends a random id
made on this PC (the same one every day), the overlay version and the language of the labels. No name, no Steam id, no hardware or match data; the
server does not store IP addresses. Change your mind: python usage.py yes | no"""
import json
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

import words

VERSION = "2026.12.19"
ADDRESS = "https://dota-shop-advisor-stats.karyaboyraz.workers.dev/ping"
MEMORY = Path(__file__).parent / "run" / "usage.json"


def load():
    try:
        return json.loads(MEMORY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def choose(share):
    """The player's answer. "No" also forgets the number."""
    MEMORY.parent.mkdir(exist_ok=True)
    MEMORY.write_text(json.dumps({"share": True, "id": load().get("id") or uuid.uuid4().hex} if share else {"share": False}), encoding="utf-8")


def send(row):
    request = urllib.request.Request(ADDRESS, json.dumps(row).encode(), {
        "Content-Type": "application/json", "User-Agent": "dota-shop-advisor"})
    urllib.request.urlopen(request, timeout=5).close()


def ping(today=None):
    """Sends at most once a day; True if it sent. Without a yes, nothing leaves the PC."""
    known, today = load(), today or time.strftime("%Y-%m-%d", time.gmtime())
    if known.get("share") is not True or VERSION == "dev" or known.get("day") == today:
        return False
    send({"id": known["id"], "version": VERSION, "language": words.language().lower()})
    now = load()
    if now.get("share") is True and now.get("id") == known["id"]:  # the player may have said no in the meantime
        MEMORY.write_text(json.dumps({**now, "day": today}), encoding="utf-8")
    return True


def quietly():
    """In the background: the overlay never waits for it and never shows an error."""
    def run():
        while True:
            try:
                ping()
            except Exception:
                pass
            time.sleep(3600)
    if load().get("share") is True:
        threading.Thread(target=run, daemon=True).start()


if __name__ == "__main__":
    if sys.argv[1:] in (["yes"], ["no"]):
        choose(sys.argv[1] == "yes")
    print("Counted as a user:", "yes" if load().get("share") else "no")
