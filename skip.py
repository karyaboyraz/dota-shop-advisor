"""Items the player does not want suggested: for this match (a teammate already carries that aura) or always."""
import json


class Skips:
    def __init__(self, memory=None):
        self.memory, self.match, self.once, self.always = memory, None, set(), set()
        try:
            saved = json.loads(memory.read_text(encoding="utf-8"))
            self.match, self.once, self.always = saved["match"], set(saved["once"]), set(saved["always"])
        except (AttributeError, OSError, ValueError, KeyError, TypeError):
            pass

    @property
    def keys(self):
        return self.once | self.always

    def add(self, key, always=False):
        (self.always if always else self.once).add(key)
        self.save()

    def remove(self, key):
        self.once.discard(key)
        self.always.discard(key)
        self.save()

    def begin(self, match):
        """A new match clears the match-only list."""
        if match and match != "0" and match != self.match:
            self.match, self.once = match, set()
            self.save()

    def save(self):
        if self.memory:
            self.memory.parent.mkdir(exist_ok=True)
            self.memory.write_text(json.dumps({"match": self.match, "once": sorted(self.once), "always": sorted(self.always)}),
                                   encoding="utf-8")


def under(point, cards, titles):
    """The item the cursor is over, or None. cards and titles: [(item_key, (text, x, y, w, h))] in 1440p coordinates.
    A card reaches from its name to the price below it; a column title reaches down to its big icon."""
    px, py = point
    # a title whose "TOTAL:" line could not be read arrives with the cards
    titles = [*titles, *(c for c in cards if c[1][2] < 200)]
    cards = [c for c in cards if c[1][2] >= 200]
    for boxes, left, right, top, bottom in ((cards, 100, 240, 25, 70), (titles, 110, 110, 20, 210)):
        for key, (_, x, y, w, h) in boxes:
            middle = x + w / 2
            start, end = (x - left, x + right) if boxes is cards else (middle - left - 40, middle + right + 40)
            if start <= px <= end and y - top <= py <= y + bottom:
                return key


def allowed(answer, names):
    """The model's answer without the skipped items. names: their display names."""
    gone = [n.lower() for n in names]
    keep = lambda label: not any(n in str(label or "").lower() for n in gone)
    return {**answer, "picks": [p for p in answer["picks"] if keep(p.get("label"))],
            "pin": answer.get("pin") if keep(answer.get("pin")) else None,
            "focus": answer.get("focus") if keep(answer.get("focus")) else None}
