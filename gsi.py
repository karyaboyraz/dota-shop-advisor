"""Dota Game State Integration: hero, gold and inventory come from Valve's official channel."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = 3911


class State:
    def __init__(self):
        self.hero, self.gold, self.items, self.raw = "", None, [], {}

    def update(self, data):
        self.raw = data
        hero = data.get("hero", {}).get("name")
        if hero:
            self.hero = hero
        player = data.get("player", {})
        if "gold" in player:
            self.gold = int(player["gold"])
        items = data.get("items")
        if items:
            self.items = [v["name"] for k, v in items.items()
                          if k.startswith(("slot", "stash")) and v.get("name") not in (None, "empty")]

    @property
    def shard(self):
        return shard(self.raw)


def impersonal(raw):
    """The game data without who plays: no Steam id, name, match id or score. For files the player may send to somebody."""
    raw = raw or {}
    return {"hero": raw.get("hero"), "items": raw.get("items"), "player": {"gold": (raw.get("player") or {}).get("gold")}}


def shard(raw):
    """Has Aghanim's Shard been taken: True, False; None if the game did not report it. It does not show in the inventory list."""
    return ((raw or {}).get("hero") or {}).get("aghanims_shard")


def capped(raw):
    """Asmodeal's Unwavering Condition is carried and its maximum health (1,800) is reached: more health does nothing."""
    raw = raw or {}
    held = [slot.get("name") for slot in (raw.get("items") or {}).values() if isinstance(slot, dict)]
    return "item_dark_carnival_unwavering_condition" in held and ((raw.get("hero") or {}).get("max_health") or 0) >= 1700


def serve(state):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            try:
                state.update(json.loads(body))
            except (ValueError, TypeError, AttributeError, KeyError):
                pass
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
