"""Augment sockets in the inventory: reads them from the screen, tracks which augment is where, says where to put the waiting one.

Measured (2560x1440, recordings of 16-17 Dec 2026, Dawnbreaker and Muerta): the dots sit in two columns like a honeycomb. An empty
socket is dark gray with a white glint at the lower right; common is green, uncommon blue, rare purple, legendary yellow, ancient
orange, penalty-only red; an augment with a penalty has its colored dot ringed in dark red. In the backpack the dots are drawn gray:
not read (None).
Not measured: the waiting Cleanser and the legendary gear (taken from the shop icons), anything above ancient (Divine, Immortal): not read.
"""
import json
import re
import time
from collections import Counter
from functools import lru_cache
from math import dist
from pathlib import Path

from PIL import Image

import augments
import economy
import matcher

RARITIES = ("common", "uncommon", "rare", "legendary", "ancient")   # ancient is not sold, the Upgrader makes it from legendary
LEFT, TOP, RIGHT, BOTTOM = AREA = 1100, 1244, 2200, 1440   # area read; wide for heroes that shift the panel
FRAME = 1737                                               # right edge of the inventory frame
CORE = {"common": (6, 250, 22), "uncommon": (10, 155, 250), "rare": (245, 10, 245), "penalty": (250, 20, 5),
        "legendary": (253, 252, 10), "ancient": (252, 150, 5)}
RING = ((-4, -3), (-5, -1), (-5, 2), (-4, 3), (-4, 4), (-3, 5), (-2, 5), (-1, 5), (0, 5), (1, 5), (2, 5), (3, 5), (4, 4),
        (4, 3), (5, 2), (5, -1), (5, -2), (4, -3), (4, -4), (3, -5), (2, -5))   # pixels the penalty ring falls on
DAEDALUS = "item_greater_crit"
BARGAIN = "Hexed Bargain"  # Asmodeal's discount. Like all NPC augments (Glass Cannon, Grow ...) it is ancient, i.e. orange
BIG, LATE = 5, 13   # judgment call: sockets of a "big" item, the round from which no Amplifier is expected
SCRAP = 1500, 100  # Recycleseus: max cost of the component to give (limit of the measured use), min gain (JUDGMENT CALL)
SHOES = re.compile("boots(?!_of_elves)|treads|sabatons|greaves|striders|slippers_of_the_abyss")  # boots are never scrapped
# below this an item is on its way out (lasting(), %). Socket in act 2, lose it: s + 0.4 (1 - s); wait a shop for a lasting item: ~0.7-0.8
STAYS = 50


def recipes(catalog, key):
    """Recipes of the item (Power Treads has three), recipe scrolls removed; [[]] for a base component."""
    return [[p for p in option if "recipe" not in p] for option in catalog.items.get(key, {"options": [[]]})["options"]]


@lru_cache(None)
def count(catalog, key):
    """Number of sockets of the item = number of base components in it."""
    return sum(count(catalog, p) for p in recipes(catalog, key)[0]) or 1


def gsi_slots(raw):
    """The 9 slots from the raw state the game reports: item key or None."""
    items = (raw or {}).get("items")
    return items and [{"empty": None}.get(n, n) for n in [items.get(f"slot{i}", {}).get("name") for i in range(9)]]


def mean(at, x, y, spots=tuple((i, j) for i in (-1, 0, 1) for j in (-1, 0, 1))):
    found = [at(x + a, y + b) for a, b in spots]
    return tuple(sum(c) / len(found) for c in zip(*found))


def open_panel(image):
    """(pixel reader, horizontal shift); (None, 0) if the inventory is not visible. The reader takes 2560x1440 coordinates."""
    size, scale = (RIGHT - LEFT, BOTTOM - TOP), image.height / 1440
    part = image.crop(AREA) if scale == 1 else image.resize(size, Image.BICUBIC, box=[v * scale for v in AREA])
    pixels = part.convert("RGB").load()

    def at(x, y):
        return pixels[x - LEFT, y - TOP]
    for x in sorted(range(LEFT + 280, RIGHT - 110), key=lambda x: abs(x - FRAME)):
        if sum(dist(at(x, y), (134, 112, 97)) < 40 and dist(at(x - 1, y), (96, 77, 63)) < 40 and max(at(x - 3, y)) < 80
               and dist(at(x - 267, y), (88, 73, 66)) < 40 for y in (1270, 1285, 1300, 1340, 1355, 1370)) >= 2:
            return at, x - FRAME  # right and left edge lines are visible at two heights at least
    return None, 0


def offset(n):
    """Position of socket n relative to the first dot: lower left, lower right, above the left one, above the right one ..."""
    return 9 * (n % 2), -5 * (n % 2) - 10 * (n // 2)


@lru_cache(None)
def ring_spots(n, total):
    """Ring pixels not covered by neighboring dots, and the background outside them."""
    (x, y), others = offset(n), [offset(m) for m in range(total) if m != n]

    def clear(spots, room):
        return [(a, b) for a, b in spots if all((x + a - u - .5) ** 2 + (y + b - v + .5) ** 2 > room for u, v in others)]
    return clear(RING, 49), clear([(round(a * 1.5), round(b * 1.5)) for a, b in clear(RING, 49)], 60)


def read_dot(at, left, top, n, total):
    """(kind, augment rarity), e.g. ("mixed", "rare"); (None, None) if the dot is not proven."""
    def redness(spots):
        r, g, b = mean(at, x, y, spots)
        return (r - (g + b) / 2) / (r + g + b + 9)
    x, y = left + offset(n)[0], top + offset(n)[1]
    core = mean(at, x, y, ((0, -1), (1, -1), (0, 0), (1, 0), (0, 1), (1, 1)))
    if dist(core, (44, 46, 46)) < 40:
        shine = min(sum(at(x + a, y + b)) / 3 for a, b in ((3, 1), (3, 2), (2, 3)))
        return ("empty" if shine - max(core) > 85 else None), None
    kind = next((k for k in CORE if dist(core, CORE[k]) < 45), None)
    if kind in (None, "penalty"):
        return kind, None
    ring, outside = ring_spots(n, total)
    red = 2 * redness(ring) - redness(outside) if outside else redness(ring)  # red, and redder than the background
    return ("mixed" if red > .55 else kind if red < .42 else None), kind


def read_slots(image, items, catalog=None):
    """9 slots: {slot, key, sockets, colors, box, match}. items: a list of 9 (gsi_slots) or the ordered list of filled slots.

    colors: rarity of the augment (also for "mixed" ones). match: does the dot count agree with count(); None: unknown
    (no catalog, inventory closed, backpack). If one slot contradicts, all are False: the screen lags or the inventory is someone else's."""
    (at, shift), found, bare, items, clash = open_panel(image), [], {}, list(items or ()), False
    for slot in range(9):
        left, top, bag, dots = 1478 + 88 * (slot % 3) + shift, (1258, 1322, 1391)[slot // 3], slot > 5, []
        if at:
            cloth = [at(left + a, top + b) for a in (12, 28, 44, 60, 70) for b in ((6, 16, 28) if bag else (10, 24, 38, 50))]
            bare[slot] = all(max(p) < 45 if bag else 45 < p[0] < 125 and -3 <= p[0] - p[2] < 32 for p in cloth)
            limit = 0 if bag or bare[slot] else 8
            size = next((n for n in range(limit) if not any(read_dot(at, left + 9, top + 52, n, 8))), limit)
            dots = [read_dot(at, left + 9, top + 52, n, size) for n in range(size)]
        found.append({"slot": slot, "key": None, "sockets": [d[0] for d in dots], "colors": [d[1] for d in dots],
                      "box": (left, top, 80, 35 if bag else 60), "match": None})
    if len(items) < 9:  # ordered list: positions are known only if the filled-slot count agrees
        full = [n for n in bare if not bare[n]]
        items = [items[full.index(n)] if n in full else None for n in range(9)] if len(full) == len(items) else []
    for entry, key in zip(found, items):
        slot, entry["key"] = entry["slot"], key
        size, seen = count(catalog, key) if key and catalog else 0, len(entry["sockets"])
        if catalog and key and key not in catalog.items:
            size = seen  # an NPC's item is in no recipe: Unwavering Condition has 4 sockets (counted as 1, it made the whole bag
            # unreadable from the second boss to the finale: no free sockets, no penalties, no advice at Ditto or Recycleseus; 17 Dec)
        if at and (bare[slot] == bool(key) or size and slot < 6 or key and slot < 6 and catalog and key not in catalog.items):
            entry["match"] = bare[slot] != bool(key) and seen == size
        for name in ("sockets", "colors") if key and not bare.get(slot) else ():
            entry[name] += [None] * (size - seen)
        clash |= entry["match"] is False and (bare[slot] or not key or seen > 0 and key in catalog.items)  # covered: not a contradiction
    for entry in found:
        if clash and entry["match"]:
            entry["match"] = False
    return found


def hue(color):
    """Rarity from the gear color; None for dark and pale colors. The Upgrader's copper also reads "legendary"; its position differs."""
    r, g, b = color
    if max(color) < 105 or max(color) - min(color) < 50:
        return None
    if g == max(color) or b == max(color) and g > r:
        return "common" if g > b else "uncommon"
    return "rare" if b > g + 35 and r > g + 35 else "red" if r > 2 * g else "legendary" if g > b else None


def gear(at, x, y, grow):
    """Waiting icon -> (kind, rarity, has penalty) or None."""
    def spots(*places):
        return [hue(mean(at, x + round(a * grow), y + round(b * grow))) for a, b in places]
    def yellow(place):
        red, green, blue = mean(at, x + round(place[0] * grow), y + round(place[1] * grow))
        return red > 160 and green > 110 and green > 2 * blue
    teeth = spots((-8, 17), (12, 16), (19, -4))  # three teeth of the augment gear that the penalty eye does not cover
    if teeth[0] in RARITIES and len(set(teeth)) == 1:
        return "augment", teeth[0], spots((-15, -5), (-4, -5), (-12, 0), (-6, 1)).count("red") >= 3
    if teeth == ["red"] * 3 and max(mean(at, x - 1, y - 15)) < 130:  # NPC augment: orange-red gear, dark hub
        return "event", "ancient", False
    if set(spots((-1, -15), (-15, 10), (-16, -7))) == {"legendary"}:  # copper gear: the same on all tools, told apart by the yellow mark
        arrow = [yellow(p) for p in ((5, 8), (0, 12), (10, 12), (-1, 3), (11, 3))] == [True, True, True, False, False]
        return ("upgrader" if arrow else "other", None, False) if arrow or grow > 1.1 else None
    if spots((9, 10)) == ["legendary"] and spots((-8, -1), (-8, 4), (-5, 8), (-3, 5)).count("red") >= 3:
        return "cleanser", None, False  # an eye, with a yellow cross at its lower right
    lit = min(max(at(x + a, y + b)) for a, b in ((-12, 12), (-6, 14), (0, 14), (6, 12), (0, 8))) > 110
    return ("other", None, False) if lit and grow > 1.1 else None


def waiting_all(image):
    """Things waiting below one another to the right of the inventory, not yet socketed (top to bottom)."""
    (at, shift), found = open_panel(image), []
    for y in (1308, 1359, 1410) if at else ():  # a newly arrived icon grows and shrinks
        kind, rarity, penalty = next(filter(None, (gear(at, 1775 + shift, y, g) for g in (1, 1.1, 1.2))), (None,) * 3)
        if not kind:
            break
        found.append({"kind": kind, "rarity": rarity, "penalty": penalty,
                      "line": [f"waiting {kind}", 1751 + shift, y - 24, 48, 48]})
    return found


def waiting(image):
    """The topmost waiting one: {kind, rarity, penalty, line} or None."""
    return next(iter(waiting_all(image)), None)


def mark_of(card):
    """Augment and penalty on a shop card or a single offer; None if the card is clean."""
    augment, penalties = card.get("augment", card) or {}, [[p["stat"], p["amount"]] for p in card["penalties"]]
    mark = {**{name: augment.get(name) for name in ("ability", "stat", "amount", "rarity")}, "penalties": penalties}
    return mark if augment or penalties else None


def look(mark):
    return mark["rarity"], bool(mark["penalties"])


def looks(slot):
    """Filled dots of the slot, in look() form."""
    return [(color, kind in ("mixed", "penalty")) for kind, color in zip(slot["sockets"], slot["colors"]) if kind != "empty"]


class Ledger:
    """Which augment and penalty each item has. observe() guesses from the shop, confirm() fits it to the dots on screen."""

    def __init__(self, path=None):
        self.path, self.hero, self.gold, self.offer, self.round = path, None, None, None, None
        self.items, self.loose, self.cards, self.swapped = [], [], {}, False
        # items: [{key, marks, sure}], loose: [mark], cards: {key: [[price, mark]]}
        augments.affixes(), augments.costs()  # load the tables now so the first decision does not wait
        try:
            if path and time.time() - path.stat().st_mtime < 5400:  # anything older belongs to another match
                self.__dict__.update({**json.loads(path.read_text(encoding="utf-8")), "path": path})
        except (OSError, ValueError):
            pass

    def save(self):
        if self.path:
            self.path.parent.mkdir(exist_ok=True)
            self.path.write_text(json.dumps({**self.__dict__, "path": None}, ensure_ascii=False), encoding="utf-8")

    def find(self, key, dots=(), used=()):
        """Record of the item; if there are two of the same item, the one matching the dots first, then the unsure one."""
        rows = [row for row in self.items if row["key"] == key and not any(row is u for u in used)]
        off = [Counter(map(look, row["marks"])) != Counter(dots) for row in rows]
        return min(zip(off, rows), key=lambda r: (r[0], r[0] == r[1]["sure"]), default=(0, None))[1]

    def observe(self, catalog, hero, owned, shop, gold=None):
        """New frame: the items in hand and the reader.read_shop result."""
        if hero != self.hero:
            self.__dict__.update({**Ledger().__dict__, "path": self.path, "hero": hero})
        if not owned:
            return  # the inventory is never empty: the game report is incomplete
        spent, fresh = self.gold - gold if None not in (self.gold, gold) else None, list(owned)
        gone = [row for row in self.items if row["key"] not in fresh or fresh.remove(row["key"])]  # remove returns None
        kept = [row for row in self.items if not any(row is g for g in gone)]
        for row, twin in [(r, t) for r in gone for t in kept if t["key"] == r["key"] and t["marks"] != r["marks"]]:
            row["sure"] = twin["sure"] = False  # unclear which of the two twins left
        for key in sorted(fresh, key=lambda k: -catalog.items.get(k, {"cost": 0})["cost"]):
            marks, sure = self.origin(catalog, key, gone, spent if len(fresh) == 1 else None)
            kept.append({"key": key, "marks": marks, "sure": sure})
        self.items, self.gold = kept, gold if gold is not None else self.gold
        offer = shop["augment_offer"] and mark_of(shop["augment_offer"])
        if self.offer and spent == self.offer[0] and offer != self.offer[1]:
            self.loose.append(self.offer[1])
        for row in self.items if self.loose else ():  # the shop does not say where it was socketed, confirm() finds out
            row["sure"] = row["sure"] and len(row["marks"]) == count(catalog, row["key"])
        self.offer = [shop["augment_offer"]["price"], offer] if offer else None if spent else self.offer
        sale = [(c["key"], c["price"], mark_of(c)) for column in shop["columns"] for c in column["cards"] if not c["owned"]]
        sale += [(o["key"], o["price"], None) for o in shop["limited"]]  # the sockets of a limited-time-offer item are empty
        if shop.get("stage", {}).get("round") not in (None, self.round):  # the cards of the old round can no longer be bought
            self.round, self.cards = shop["stage"]["round"], {}
        self.cards = {**self.cards, **{key: [[price, mark] for k, price, mark in sale if k == key] for key, _, _ in sale}}
        self.save()

    def origin(self, catalog, key, gone, spent=None):
        """What the new item carries -> (records, sure?): from the components in hand, else from the card seen."""
        def inside(k):
            return any(r["key"] == k for r in gone) or any(inside(p) for option in recipes(catalog, k) for p in option)
        for row in [r for r in gone if r["key"] == key][:1]:
            gone.remove(row)
            return row["marks"], row["sure"]
        if key in self.cards and not inside(key):
            seen = [card for card in self.cards[key] if card[0] == spent is not None] or self.cards[key]
            return [seen[0][1]] if seen[0][1] else [], all(card[1] == seen[0][1] for card in seen)
        option = max(recipes(catalog, key), key=lambda parts: sum(inside(p) or p in self.cards for p in parts))
        parts = [self.origin(catalog, p, gone) for p in option]
        return [mark for marks, _ in parts for mark in marks], bool(parts) and all(sure for _, sure in parts)

    def confirm(self, slots, waits=None, hexed=False):
        """What the screen shows wins: a record without a dot is deleted, a dot without a record is stored unnamed. waits: waiting_all()."""
        if not any(slot["match"] for slot in slots):
            return  # could be someone else's inventory: learn nothing
        ready = [(slot["key"], looks(slot)) for slot in slots if slot["key"] and slot["match"] and None not in slot["sockets"]]
        settled = [(row["key"], Counter(map(look, row["marks"]))) for row in self.items]
        moved = {key: Counter(dots) for key, dots in ready if (key, Counter(dots)) not in settled}
        swap = len(moved) > 1 and all(list(moved.values()).count(old) == [d for k, d in settled if k in moved].count(old)
                                      for key, old in settled if key in moved)
        self.swapped = swap and not self.swapped
        if self.swapped:
            return  # two items swapped and the screen lags a frame: do not mix up names; if it persists it is correct
        placed, used = self.loose if waits is not None else [], []
        if waits is not None:
            self.loose = [self.take((w["rarity"], w["penalty"]), placed) if w["kind"] == "augment" else
                          {"ability": BARGAIN if hexed else None, "stat": "shop item cost" if hexed else None,
                           "amount": -10 if hexed else None, "rarity": w["rarity"], "penalties": []}
                          for w in waits if w["kind"] in ("augment", "event")]
            if any(w["kind"] == "event" for w in waits):  # still waiting: must not count as socketed at the same time
                placed[:] = [m for m in placed if m["rarity"] != RARITIES[-1]]
        for key, dots in sorted(ready, key=lambda r: (r[0], Counter(r[1])) not in settled):  # keeps twins apart: matches first
            row = self.find(key, dots, used) or {"key": key, "marks": []}
            if not any(row is r for r in self.items):
                self.items.append(row)
            used.append(row)
            dots.sort(key=lambda dot: dot not in map(look, row["marks"]))  # dots that match a record exactly choose first
            row.update(marks=[self.take(dot, row["marks"], placed) for dot in dots], sure=True)
        self.save()

    @staticmethod
    def take(dot, *pools):
        """Pulls the dot's record: the same, one differing in penalty, one raised by the Upgrader; else a record with unknown name."""
        (color, penalty), lower = dot, dict(zip(RARITIES[1:], RARITIES)).get(dot[0])
        for wanted in (dot, (color, not penalty), (lower, penalty)) if color else (dot,):
            for pool, mark in [(pool, mark) for pool in pools for mark in pool if look(mark) == wanted]:
                pool.remove(mark)
                same = mark["rarity"] == color  # when upgraded, the penalty also grows one step
                return {**mark, "rarity": color, "amount": mark["amount"] if same else None, "penalties": [
                    [stat, amount if same else None] for stat, amount in mark["penalties"] or [[None, None]]] if penalty else []}
        return {**dict.fromkeys(("ability", "stat", "amount")), "rarity": color, "penalties": [[None, None]] if penalty else []}


@lru_cache(None)
def uses(catalog, hero):
    """{component: items made from it}; those in the hero's pool or book (Dawnbreaker's Wind Waker is not in the pool)."""
    from planner import book  # imported here so that planner can use this module
    found, likely = {}, matcher.likely_keys(catalog, hero)
    for key, item in catalog.items.items():
        for part in {p for option in item["options"] for p in option} if key in likely or item["name"] in book(hero) else ():
            found.setdefault(part, []).append(key)
    return found


@lru_cache(5000)
def future(catalog, hero, key, keep, owned=frozenset()):
    """(lasting score 0-100, final form): act-3 value of the item or of what is made from it and not yet owned."""
    from planner import book
    row = book(hero).get(catalog.items[key]["name"]) if key in catalog.items else None
    grown = [future(catalog, hero, k, keep, owned) for k in uses(catalog, hero).get(key, ()) if k not in owned]
    return max([(row["acts"][2] if row else 0, key)] + [(value * keep, final) for value, final in grown])


@lru_cache(None)
def lasting(key, act):
    """Probability, in %, that the item or what is made from it is in a main slot at the end of the match; measured over 2,463 matches
    (kept.json). On combining, all augments carry over. future()'s guess from the book ranked the staying vs the leaving item
    correctly 66% of the time, this table 86%: the guess had Wraith Band as lasting (57) and Power Treads as its equal (64);
    in reality they are 6% and 90%."""
    return json.loads((Path(__file__).parent / "kept.json").read_text(encoding="utf-8")).get(key, (50, 50, 50))[act - 1]


def worth(hero, mark, rarity, key, stage):
    """Gold value of the augment at that rarity; the average if its name is unknown."""
    if mark["ability"] == BARGAIN:
        return 0
    if rarity == mark["rarity"] == "ancient" and not mark["ability"]:
        rarity = "uncommon"  # an ancient with unknown name is an NPC augment: its effect is unclear, counted as uncommon
    if rarity == "ancient":  # measured: 50% rare, 75% legendary, 100% ancient
        return 2 * worth(hero, mark, "legendary", key, stage) - worth(hero, mark, "rare", key, stage)
    tier, name = RARITIES.index(rarity), mark["ability"]
    value = name and augments.augment_value(hero, name, mark["stat"], None, rarity, stage, (key,))
    return value or .8 * augments.worth_of(tier, (tier + 1) / 4) * augments.stage_factor(stage)


def toll(hero, penalty, stage, rarity):
    """Gold equivalent of the penalty; the average of all penalties if its kind is unknown."""
    costs = [augments.penalty_cost(hero, stat, None, stage, rarity=rarity) or 0 for stat in augments.PENALTIES]
    return penalty[0] and augments.penalty_cost(hero, *penalty, stage, rarity=rarity) or sum(costs) / len(costs)


def best_slot(catalog, hero, owned_slots, slots, waiting, ledger=None, round_no=None, must=False):
    """Slot where the waiting thing should go: (read_slots record, short reason); None if there is nothing solid to say.
    must: the game is asking right now, so the least bad empty socket is named too."""
    round_no, ranked, ledger = round_no or 1, [], ledger or Ledger()
    stage, kind = ((round_no - 1) // 5 + 1, (round_no - 1) % 5 + 1), waiting and waiting["kind"]
    real = owned_slots if owned_slots and len(owned_slots) == 9 else [slot["key"] for slot in slots]
    for slot in slots[:6] if kind and hero else ():  # augments do not work in the backpack
        key, dots, item = slot["key"], looks(slot), catalog.items.get(slot["key"])
        if not key or not item and not slot["sockets"]:
            continue
        if not slot["match"] or real[slot["slot"]] != key:
            return None  # an item is covered: it could be the best, so the frame must not jump to another
        if None in slot["sockets"]:  # a dot with unrecognized color: do not socket there, but it may be the one to upgrade
            ranked += [(False, 0, slot, "", True)] if kind != "augment" else []
            continue
        row = ledger.find(key, dots)
        marks = row["marks"] if row and Counter(map(look, row["marks"])) == Counter(dots) else [Ledger.take(d) for d in dots]
        _, final = future(catalog, hero, key, .9 if round_no < LATE else .6, frozenset(real))
        stays = lasting(key, economy.act_of(round_no)) if item else 100  # Unwavering Condition is never sold and has four sockets
        price = item["cost"] if item else 0
        if kind == "event" and "empty" in slot["sockets"]:  # its effect starts only once socketed, which item it sits in does not matter:
            free = slot["sockets"].count("empty")           # do not use up the socket meant for Item Base Stats or the Amplifier
            ranked.append((True, stays + 5 * free - 200 * (final == DAEDALUS) - 100 * (free == 1 and count(catalog, key) >= BIG),
                           slot, "NPC augment", False))
        if kind == "augment":
            wanted = waiting["rarity"], waiting["penalty"]
            new = next((m for m in ledger.loose if look(m) == wanted), None) or Ledger.take(wanted)
            ranked += place(catalog, hero, slot, marks, new, stays, final, round_no, stage)
        for mark in marks:
            rarity, name, stats = mark["rarity"], mark["ability"], mark["ability"] == "Item Base Stats"
            if kind == "upgrader" and rarity and rarity != RARITIES[-1]:  # anything above ancient has not been seen
                gain = worth(hero, mark, RARITIES[RARITIES.index(rarity) + 1], key, stage) - worth(hero, mark, rarity, key, stage)
                gain *= min(1, price / 2000) if stats else 1  # a cheap item's stats stay small even when boosted
                if mark["penalties"]:  # the penalty also grows one step (measured: health -120 → -150)
                    gain -= toll(hero, [mark["penalties"][0][0], None], stage, "common")
                if gain > 0:
                    ranked.append((stats and price >= 2000, gain * (.5 + stays / 200), slot,
                                   f"upgrade {rarity} {name or 'augment'}", not name))
            elif kind == "cleanser" and mark["penalties"]:
                cost, stat = toll(hero, mark["penalties"][0], stage, rarity), mark["penalties"][0][0]
                ranked.append((True, cost * (.5 + stays / 200), slot, f"cleanse {stat or 'penalty'}", not stat))
    if must and kind == "augment" and not ranked:
        free = [slot for slot in slots[:6] if slot["match"] and "empty" in slot["sockets"]]
        ranked = [(True, lasting(slot["key"], economy.act_of(round_no)), slot, "free socket", False) for slot in free]
    best = max(ranked, key=lambda r: r[:2], default=None)
    # do not pick an unnamed augment while another slot has an unreadable color (until 3-2). Among the unnamed ones the best guess
    # is still shown: an unused tool is wasted (17 Dec: a 1,245-gold Upgrader waited five shops)
    if best and (not best[3] or best[4] and round_no < 12 and any(not r[3] and r[2] is not best[2] for r in ranked)):
        return None
    return best and (best[2], f"{best[3]} in {catalog.items.get(best[2]['key'], {'name': best[2]['key']})['name']}")


def picker(image):
    """Is the NPC's "Eşya seç" ("pick an item") grid open: the thin frame on its left edge (measured: 17 Dec, Ditto; a single sample)."""
    scale = image.height / 1440

    def column(x):
        spots = [image.getpixel((round(x * scale), round(y * scale)))[:3] for y in range(580, 830, 10)]
        return tuple(sum(c) / len(c) for c in zip(*spots))
    return dist(column(1144), (88, 71, 65)) < 22 and max(column(1140)) < 35 and max(column(1150)) < 35


def grid(slot):
    """The slot's box in the "Eşya seç" ("pick an item") grid."""
    return 1171 + 103 * (slot % 3), (591, 668, 762)[slot // 3], 93, 66



def board(slot, why, shift=0):
    """The gear to click in the "choose a socket" window (measured on both of its places): the empty one, the one to replace or upgrade,
    or the first penalty; the whole cell if none of them is seen. A wrong click destroys an augment."""
    x, y, seen = 1204 + shift + 406 * (slot["slot"] % 3), 956 + 86 * (slot["slot"] // 3), slot["sockets"]
    old = re.search(r"replaces (\w+)|upgrade (\w+)", why)
    found = (seen if old[1] else slot["colors"], (old[1] or old[2],)) if old else (
        seen, ("penalty", "mixed") if why.startswith("cleanse") else ("empty",))
    spot = next((n for n, kind in enumerate(found[0]) if kind in found[1]), None)
    if spot is None:
        return x, y, 400, 80
    return x + 100 + (43 if len(seen) < 7 else 34) * spot, y + 12, 52, 54


def marks_in(slot, ledger):
    """Augments in the slot: dots from the screen; name and penalty from the record. If the dots are not readable (backpack), only if the
    record is certain and identical across all items of the same name; else None: a copy without augments in the bag
    used to be credited with the other copy's augment, and got scrapped."""
    dots = looks(slot)
    if not slot["match"]:
        rows = [row for row in ledger.items if row["key"] == slot["key"]]
        return rows[0]["marks"] if rows and all(row["sure"] and row["marks"] == rows[0]["marks"] for row in rows) else None
    row = ledger.find(slot["key"], dots)
    return row["marks"] if row and Counter(map(look, row["marks"])) == Counter(dots) else [Ledger.take(dot) for dot in dots if dot[0]]


def net(hero, mark, key, stage):
    """Gold value of the augment with its penalty deducted."""
    return (worth(hero, mark, mark["rarity"], key, stage) if mark["rarity"] else 0) - sum(
        toll(hero, p, stage, mark["rarity"] or "common") for p in mark["penalties"])


def copy_from(catalog, hero, slots, ledger, round_no, needed=()):
    """Ditto copies a RANDOM augment of the chosen item: the slot record of the item with the highest expected value, or None.
    (17 Dec: a Morbid Mask in the bag carrying only a legendary augment was better than an Ermacor with seven filled sockets.)"""
    stage, ranked = ((round_no - 1) // 5 + 1, (round_no - 1) % 5 + 1), []
    for slot in slots:
        marks = marks_in(slot, ledger) if slot["key"] in catalog.items else []
        if marks:
            ranked.append((sum(net(hero, m, slot["key"], stage) for m in marks) / len(marks), slot["slot"], slot))
    best = max(ranked, default=None)
    return best and best[0] > 0 and best[2] or None


def scrap_from(catalog, hero, slots, ledger, round_no, needed=()):
    """Recycleseus destroys the item and extracts its augments (free since patch 7026): the spare component to give, or None.
    Those who took it won +2.7 ±1.1 more than those who passed (positive in all four methods); 85% of what is given is a cheap
    single-augment component like Fluffy Hat or Void Stone. Which component is better could not be measured; the filter exists
    to prevent an irreversible loss."""
    stage, ranked = ((round_no - 1) // 5 + 1, (round_no - 1) % 5 + 1), []
    full = len(slots) >= 6 and all(slot["key"] for slot in slots[:6])
    for slot in slots:
        key = slot["key"]
        if key not in catalog.items or key in needed or catalog.items[key]["cost"] >= SCRAP[0] or SHOES.search(key):
            continue
        marks = marks_in(slot, ledger) or []
        # a part that usually stays is given only from six full slots, where the next item pushes it out, and for a rare or better
        # augment (18 Dec: a Broom Handle with a legendary one; 288 such uses won 3.7 +-2.7 more than leaving, the others 1.4 +-2.7)
        stays = slot["slot"] < 6 and lasting(key, economy.act_of(round_no)) >= STAYS
        if stays and not (full and any(m["rarity"] in ("rare", "legendary", "ancient") for m in marks)):
            continue
        room = sum(s["sockets"].count("empty") for s in slots[:6] if s is not slot and s["key"] in catalog.items)
        gain = sum(net(hero, m, key, stage) for m in marks) - (.5 if stays else .25) * catalog.items[key]["cost"]
        if marks and room >= len(marks) and gain >= SCRAP[1]:
            ranked.append((gain, slot["slot"], slot))
    return max(ranked)[2] if ranked else None


GIVES = {"Ditto": copy_from, "Recycleseus": scrap_from}


def place(catalog, hero, slot, marks, new, stays, final, round_no, stage):
    """If the augment goes into this item -> [(priority, score, slot, reason, coin flip?)]; [] if it should not be socketed."""
    key, free, name, size = slot["key"], slot["sockets"].count("empty"), new["ability"], count(catalog, final) if final in catalog.items else len(slot["sockets"])
    mates, good = sum(bool(name) and m["ability"] == name for m in marks), sum(bool(m["rarity"]) for m in marks)
    value, strong, why = worth(hero, new, new["rarity"], key, stage), new["rarity"] in ("rare", "legendary"), f"{free} free"
    score = stays + {"Item Base Stats": 40 * (final == DAEDALUS) + min(25, catalog.items[key]["cost"] / 250 if key in catalog.items else 0),
                     "Augment Amplifier": 12 * good}.get(name, 0)
    skill = name not in ("Item Base Stats", "Augment Amplifier")
    last = skill and free == 1 and good and count(catalog, key) >= BIG and round_no < LATE  # leave it to the Amplifier
    core = skill and final == DAEDALUS and round_no < LATE  # Daedalus's sockets wait for Item Base Stats
    if skill:  # abilities should gather in the big item that lasts, a weak augment may go to an item that will leave
        score += 8 * mates + 2 * good + 3 * size * (size >= BIG) - 45 * (final == DAEDALUS)
        score -= 30 * (new["rarity"] == "common" and not mates and stays >= STAYS and (free < 3 or bool(new["penalties"])))
    doomed = stays < STAYS and strong and round_no < 11  # a good augment dies in an item that will leave: let it wait
    cost = new["penalties"] and toll(hero, new["penalties"][0], stage, new["rarity"])
    # a strong one is taken with its penalty (18 Dec: the souvenir augment with strength -9 got no place while the game asked for one)
    if last and not strong or core or doomed or cost and value <= cost and not strong:
        return []
    if not free:  # only over one without penalty and clearly less valuable; an unnamed one is replaced only if two tiers lower
        plain = [(worth(hero, m, m["rarity"], key, stage), m["rarity"]) for m in marks if not m["penalties"]
                 and m["ability"] != BARGAIN and (m["ability"] or RARITIES.index(m["rarity"]) < RARITIES.index(new["rarity"]) - 1)]
        price, old = min(plain, default=(value, None))
        if new["penalties"] or value < 2 * price:
            return []
        score, why = score - 30, f"replaces {old}"
    return [(not last, score, slot, f"{name or 'augment'} ({why}, stays {stays:.0f}{', same ability' if mates else ''})", False)]
