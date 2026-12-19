"""Saves every new shop / choice screen for improving the algorithm (run/dataset)."""
import json
import time
from pathlib import Path

import matcher

FOLDER = Path(__file__).parent / "run" / "dataset"


class Recorder:
    def __init__(self, folder=FOLDER, clock=time.time):
        self.folder, self.clock = Path(folder), clock
        self.seen, self.last = set(), 0.0

    def add(self, catalog, image, lines, state, frames, blocked=(), plan=None):
        """Saves if the screen content is new; returns the file path if it saved."""
        offered = matcher.find_items(catalog, lines)
        if not matcher.shop_visible(offered, lines) or self.clock() - self.last < 1.5:
            return None
        signature = (tuple(sorted(k for k, _ in offered)), matcher.choice_titles(catalog, lines),
                     state.gold, tuple(sorted(state.items)))
        if signature in self.seen:
            return None
        self.seen.add(signature)
        self.last = self.clock()
        self.folder.mkdir(parents=True, exist_ok=True)
        stem = self.folder / time.strftime("%Y%m%d-%H%M%S", time.localtime(self.last))
        image.save(stem.with_suffix(".jpg"), quality=92)
        stem.with_suffix(".json").write_text(json.dumps({
            "hero": state.hero, "gold": state.gold, "items": state.items,
            "lines": lines, "frames": frames, "blocked": list(blocked), "plan": plan, "gsi": private(state.raw)}, ensure_ascii=False), encoding="utf-8")
        return stem


def private(raw):
    """The game state without who is playing: no Steam ids or player name in the training records."""
    player = {k: v for k, v in ((raw or {}).get("player") or {}).items() if k not in ("steamid", "accountid", "name")}
    return {**(raw or {}), "player": player} if raw else raw
