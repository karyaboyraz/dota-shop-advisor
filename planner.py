"""Instant, deterministic decision: splits the screen into cards and picks one move (no model).

Weights come from frequency in the winning runs; since there is no purchase-order data,
the goal is a decision that is "consistent and follows the rules", not the "best" one.
"""
import json
import re
import time
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path

import augments
import brain
import economy
import matcher
import npc
import reader
import reroll
import shopgen
from advisor import after, missing_parts, slots_left
from gamedata import hero_slug

PENALTY = {"strength": 55, "agility": 35, "intelligence": 25, "all stats": 130, "damage": 45,
           "attack speed": 22, "health": 3, "mana": 1, "spell amplification": 120, "armor": 90,
           "shop item cost": 250, "move speed": 9, "movement speed": 9}
# The limited time offer is random: over 1,862 matches, those shown it were compared with those not shown it (buyers vs non-buyers was
# measuring player skill). Buying Upgrader: +3.1 ±1.2 points in act 3, zero before; Cleanser and Shard: near zero in every act
ALWAYS, ALWAYS_FROM = ("Augment Upgrader",), 11
HERE = Path(__file__).parent
NEAR = 500              # when this close to the target, the gold is set aside
PINNED = 45             # points the player's pin adds to the item's value
OUTRANK = 8             # JUDGMENT: value gap needed to take a pinned item's component; the target must not flip between equals
STRAY = 25              # the pin on an item worth less than this is ignored (JUDGMENT; weak match data: -3.8 in 3 samples)
WORTHY = 50             # minimum value to spend gold on an unpinned item
EASY = 38               # threshold tried when no target shows up in acts 1 and 2 (those below 25 lose in measurement)
EASIER = 45             # JUDGMENT: an item at least this good beats a lone component for a target that is not in this shop
# before "save gold" without a target, the best column above this is pinned if the next income pays for it. Weak pins hold a column
# for nothing: 33 / 35 / 37 / 38 gave +46 / +72 / +105 / +114 ±26 strength over 30 (macsim, 1,620 players, 18 Dec; another match set
# at 40: +86 ±25), nearly all from the pins, not from finishing (+16 ±7). 37 keeps the pin both blind judges called good (Crystal
# Maiden 1-2, Aether Lens 37 with 1,196 gold, against "SAVE GOLD -> Tranquil Boots" not on sale)
LEAST = 37
AHEAD = .9              # intermediate item carries this share of the finished item's value (simulation: .75 = 2% fewer items, same gold)
AHEAD_LAST = .75        # in the last shop: the intermediate item will no longer become anything, only its similar effect remains
# cost of a supernatural penalty: with item value and augment count fixed, per penalty -0.81 ±0.31 win points in act 2, -0.65 ±0.21 in
# act 3, i.e. 500-1,000 gold; 3 times the average of 180 the stat prices give. Winners also finish penalized columns that much less often
# Not confirmed on random draws (+0.1 ±0.7 per penalty): do not raise it, the data cannot tell 1 from 3
TOLL = 3
BLESSING = .3           # JUDGMENT: share of the augments' gold value on a column's cards that counts for the item (a legendary one changes the plan)
TRINKET = 700           # act 1: a finished limited offer up to this price (Bracer, Soul Ring) is better than idle gold without a target
HEAP = 12               # in act 3, idle gold at this multiple of the reroll price triggers a reroll
IDLE = 900              # this much gold is not left idle without a target
MIXED = 1.2             # seconds: if the screen and the game-reported gold disagree, stay silent for at most this long
VISIT = 15              # seconds: an NPC screen unseen this long is a new visit (paid_here)
REACH = {1: 1.8, 2: 1.2, 3: 1.2, 4: 1}  # a pin must be payable within this many times the next income: act 1, act 2, act 3, 3-3
PINS = 2                # each pin blocks the place of a new offer; more than two freeze the shop
FADE = {0: 1500, 1: 2500}  # the target's score halves at this much missing gold: far, finishing in the next shop
PATIENCE = 5            # seconds: a pin suggestion that is not acted on stays this long
LINGER = 20             # ... and this long if the only other advice is to save gold
SCRAP = 30              # JUDGMENT: up to this value (with its augments) an item makes room for a better one when the six slots are full
RESALE = .6             # a sale returns 75% of the price paid, and a trinket is often bought 20% off: never promise more than this
GEMS = {"common": 10, "uncommon": 18, "rare": 30, "legendary": 45, "ancient": 45}  # JUDGMENT: value of a socketed augment for SCRAP
UPGRADE = 0             # minimum value gap for an item to replace the weakest item when slots are full (8 and 16 were worse in simulation)
LAST_GAIN = 60          # minimum expected extra gain for a reroll in the last shop (gold equivalent x final share)
LIFE = 800              # one life on difficulty 5
BILLED = .43            # chance of paying for a life by dying without one, per round
# shops before the two act bosses -> gold from which a life comes first at 0 spare lives. 4,341 replays with the early eliminations,
# state-adjusted, checked by a refuting agent: round 4, 900-2,500 gold +4.2 ±2.4 (team survives boss 1 +10.8 ±1.9); round 9 only with
# plenty of gold (2,500-4,000: +7.8 ±2.9; 900-2,500: -1.1 ±4.5). Across rounds 3-13 a life at 0 lives is worth about +2.2 ±0.9
BOSS_EVE = {4: 900, 9: 2500}
SURE = .85              # JUDGMENT: the share of the next income that is trusted
# Shard showing up does not win games (+0.9 ±2.3 per purchase) and winners take it only a quarter of the time when we pick it first: its
# value in the table is inflated
TRIM = {"Aghanim's Shard": (-20, -20, -20), **dict.fromkeys(
    ("Timeless Relic", "Apex", "Vambrace", "Ballista", "Spell Prism"), (20, 20, 0))}  # matches what winners finished in 20 thousand shops
SHARD_TRUST, SHARD_DEAR = .85, 1150  # above this price its value drops by a further fifth
WISH = 62               # the player buys every discounted Shard, in act 1 too (17 Dec, twice against the overlay): it just passes the act 1 bar
SHARD = "item_aghanims_shard"  # takes no slot; shows up in the hero row, not in the game's inventory report
_tables, _books = {}, {}


def number(text):
    found = re.findall(r"\d{1,2}[.,]\d{3}|\d{3,5}", text)
    return int(re.sub(r"[.,]", "", found[-1])) if found else None


def craft_pool(catalog, hero):
    """Items that can appear in the combine row: paths into the hero's pool, excluding those completed only in a column (Force Boots)."""
    return {k for k in matcher.likely_keys(catalog, hero) if not shopgen.column_only(k)}


def build_weights(hero):
    """{item name: 0..1}: share of winning runs that ended with the item."""
    return {name: share / 100 for name, share in (brain.load_builds(hero) or {}).get("shares", {}).items()}


def augment_fit(hero):
    """{ability: multiplier} — the ability most upgraded in winning builds is the most valuable."""
    listed = [a.split("—")[0].strip() for a in (brain.load_builds(hero) or {}).get("augments", []) if "—" in a]
    return {matcher.norm(name): max(.6, 1.3 - .15 * i) for i, name in enumerate(listed)}


def parse(catalog, hero, lines, unread=None):
    """Purchasable cards: name, price, base, augment value, penalty."""
    titles = [title for _, title, _ in matcher.columns(catalog, lines)]
    top = max((t[2] for t in titles), default=0) + 150  # cards sit below the titles; the text above is a tooltip
    heads = [(key, line) for key, line in matcher.find_items(catalog, lines, hero) if line not in titles
             and line[2] > top]
    abilities = {matcher.norm(v) for k, v in catalog.abilities.items()
                 if k.startswith(hero_slug(hero) + "_") and 5 < len(v) < 30}
    cards, fit = [], augment_fit(hero)
    for key, line in heads:
        _, x, y, _, h = line
        price = next((number(o[0]) for o in sorted(lines, key=lambda o: o[2])
                      if 0 < o[2] - y < 3.2 * h and abs(o[1] - x) < 7 * h and number(o[0])), None)
        if price is None and unread and key in unread:
            price = unread[key]  # OCR skipped the price line: upper bound from the column total
        if price is None:
            continue  # owned (OWNED) or unreadable card
        bottom = min([o[2] for _, o in heads if o[2] > y + h and abs(o[1] - x) < 60] + [y + 260])
        block = [o for o in lines if y < o[2] < bottom and x - 130 < o[1] < x + 230]
        penalty = 0
        for text, *_ in block:
            hit = re.match(r"\s*([A-Za-zİı ]+?)\s*:?\s*-\s*(\d+)", text)
            if hit:
                penalty += PENALTY.get(hit.group(1).strip().lower().replace("ı", "i"), 0) * int(hit.group(2))
        fits = [fit.get(matcher.norm(o[0]), .4) for o in block if matcher.norm(o[0]) in abilities]
        base = catalog.items[key]["cost"]
        cards.append({"key": key, "line": line, "price": price, "base": base, "penalty": penalty,
                      "augment": max(250, price - base) * max(fits) * 1.2 if fits else 0,
                      "discount": price < base})
    return cards


def table(hero):
    """tables/<hero>.json: item, souvenir and augment values (0-100)."""
    slug = hero_slug(hero)
    if slug not in _tables:
        try:
            _tables[slug] = json.loads((HERE / "tables" / f"{slug}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _tables[slug] = {}
    return _tables[slug]


def book(hero):
    """books/<hero>.json: item values measured act by act; if missing, converted from tables/."""
    slug = hero_slug(hero)
    if slug not in _books:
        try:
            _books[slug] = json.loads((HERE / "books" / f"{slug}.json").read_text(encoding="utf-8"))["items"]
        except (OSError, ValueError, KeyError):
            _books[slug] = {name: {"acts": [row["early"], (row["early"] + row["value"]) / 2, row["value"]]}
                            for name, row in table(hero).get("items", {}).items()}
        for name in TRIM.keys() & _books[slug].keys():
            row = _books[slug][name]
            _books[slug][name] = {**row, "acts": [v and min(100, max(0, v + d)) for v, d in zip(row["acts"], TRIM[name])]}
    return _books[slug]


def rows(hero):
    """The {name: early/value} format that reroll.py and simulate.py expect."""
    return {name: {"early": row["acts"][0], "value": row["acts"][2]} for name, row in book(hero).items()}


def stage_of(lines):
    """Act: 1, 2, 3; None if unreadable."""
    round_no = economy.round_of(lines)
    return round_no and economy.act_of(round_no)


# gold per point in the base components (Ogre Axe, Vitality Booster, Ring of Health, Platemail, Gloves of Haste, Claymore)
STAT_GOLD = {"bonus_strength": 100, "unholy_bonus_strength": 100, "bonus_agility": 100, "bonus_intellect": 100, "bonus_primary_stat": 100,
             "bonus_secondary_stat": 200, "bonus_all_stats": 300, "bonus_stats": 300, "bonus_selected_stat": 100, "bonus_health": 4,
             "bonus_selected_health": 4, "bonus_health_regen": 150, "bonus_mana_regen": 150, "bonus_armor": 120, "bonus_attack_speed": 28,
             "bonus_damage": 65}


def bulk(item):
    """Share of the item's worth that is maximum health (Vitality Booster: 4 gold per point; a point of strength gives 22, half its price).
    The share is taken of all its stats, not of the price: Vambrace costs 2,000 and gives twice that (18 Dec: it was not finished for 990)."""
    stats = item["stats"]
    strength = max(stats.get(k, 0) for k in ("bonus_strength", "unholy_bonus_strength", "bonus_all_stats", "bonus_stats"))
    whole = sum(price * stats.get(k, 0) for k, price in STAT_GOLD.items())
    return min(.7, (4 * (stats.get("bonus_health", 0) + stats.get("bonus_selected_health", 0)) + 44 * strength) / max(whole, item["cost"]))


class Planner:
    """Picks one move: life > upgrader > finished item > target component > pin > free reroll > save gold."""

    def __init__(self, memory=None):
        self.memory, self.match = memory, None
        self.skip = set()  # items the player told us not to suggest (skip.py); survives reset()
        self.reset()
        try:  # keep the target even if the overlay restarts mid-match; do not keep one from an old match
            if memory and time.time() - memory.stat().st_mtime < 5400:
                saved = json.loads(memory.read_text(encoding="utf-8"))
                self.hero, self.focus = saved["hero"], saved["focus"]
                self.match, self.round, self.due = saved.get("match"), saved.get("round", 1), saved.get("due", {})
        except (OSError, ValueError, KeyError):
            pass

    def wanted(self, catalog):
        """rows() without the skipped items."""
        names = {catalog.items[k]["name"] for k in self.skip if k in catalog.items}
        return {name: row for name, row in rows(self.hero).items() if name not in names}

    def reset(self):
        self.focus, self.hero, self.round, self.stage = None, None, 1, 1
        self.clean, self.sharp, self.roll, self.view, self.pinned, self.gold = None, None, None, [], [], None
        self.read, self.paid, self.chance, self.goals, self.tree = None, 0, None, [], {}
        self.life, self.cheap, self.panel = LIFE, 1, False
        self.slots = ()  # [(item, box)] the 9 inventory slots (read by bag.py)
        self.gems = ()  # augment rarities in each of those slots
        self.bulky = {}
        self.capped = False  # maximum health is at its limit (gsi.capped)
        self.offers = None  # limited time offers read cleanly: (state, offers)
        self.worthy, self.brought = WORTHY, ()  # brought: what was held on arriving at this shop
        self.lives, self.stock = None, (0, 9)  # (round, last seen column count)
        self.hearts = (0, None, None)  # (round, gold, lives last counted)
        self.counted = None  # lives in the last shop seen
        self.keepsakes, self.gifts = [], []  # souvenirs held (read by bag.py) and those offered on this screen [(name, line)]
        self.red = None  # number of red penalties on items (counted by bag.py)
        self.deals = {}  # whether there is a leftover component to give to Recycleseus (checked by bag.py)
        self.free = None  # free augment socket (counted by bag.py); None if unknown
        self.shown, self.last, self.bought, self.passed = {}, None, set(), None
        self.choice, self.told, self.mixed, self.owned = (None, None), None, None, ()
        self.visit, self.used = None, False  # (round, NPC, gold on arrival, last seen); this NPC screen was already paid for
        self.due = {}  # last seen remaining amount of pinned items; the next pick screen must not spend this gold
        self.cost = 0  # total price of the self.best set
        self.best, self.insured = [], set()  # the set that will finish now; what we had pinned as insurance before a reroll

    def begin(self, match):
        """New match (GSI matchid): even if entered with the same hero, the previous match's target and counters are cleared."""
        if not match or match == "0" or match == self.match:
            return False
        self.reset()
        self.match = match
        self.save()
        return True

    def save(self):
        if self.memory:
            self.memory.parent.mkdir(exist_ok=True)
            self.memory.write_text(json.dumps({"hero": self.hero, "focus": self.focus, "match": self.match,
                                               "round": self.round, "due": self.due}), encoding="utf-8")

    def aim_at(self, key):
        if key != self.focus:
            self.focus = key
            self.save()

    def worth(self, catalog, key, act=None, alone=False):
        """The item's value for this hero in that act, 0-100. With plenty of gold, the final build is considered."""
        name, known = catalog.items[key]["name"], book(self.hero)
        if key in self.skip:
            return 0
        if not known:
            weights = build_weights(self.hero)
            return 100 * max([weights.get(name, 0)] + [
                share * .6 for final, share in weights.items()
                for k in [next((k for k, v in catalog.items.items() if v["name"] == final), None)]
                if k and key in matcher.closure(catalog, [k])])
        rich = min(1, max(0, (self.gold or 0) - 2500) / 4000)

        def own(name):
            # expensive items are bought less in early acts: not because they are bad but because gold is short. Later acts count too
            acts = known[name]["acts"] if name in known else (0, 0, 0)
            if name == "Aghanim's Shard":
                acts = [SHARD_TRUST * v for v in acts]
            elif self.capped:
                self.bulky = self.bulky or {item["name"]: bulk(item) for item in catalog.items.values() if not item["recipe"]}
                acts = [(1 - self.bulky.get(name, 0)) * v for v in acts]
            now, late = acts[(act or self.stage) - 1], acts[2]
            return max(now, .85 * acts[min(2, act or self.stage)], .7 * late, (1 - rich) * now + rich * late)
        if alone:  # on its own, not as an intermediate item
            return own(name)
        parents = self.parents(catalog, key)
        # second Crystalys while holding Daedalus: the book value is for the first copy, and the item it leads to is already bought
        again = .6 if any(k in self.owned and catalog.items[k]["cost"] > catalog.items[key]["cost"] for k in parents) else 1
        ahead = AHEAD if self.round < economy.LAST else AHEAD_LAST
        return again * max([own(name)] + [ahead * own(catalog.items[k]["name"]) for k in parents if k not in self.owned])

    def deal(self, catalog, key, price, wish=True):
        """Its value at this price: an undiscounted Shard (1,400 in the column) loses in measurement; on sale no difference was measurable,
        there the player's wish holds (17 Dec: "shouldn't the discounted one go first"; of 24 blind votes on 12 such offers none called it a mistake)."""
        worth = self.worth(catalog, key)
        if key != SHARD:
            return worth
        if price > SHARD_DEAR:
            return .8 * worth
        worth -= SHARD_TRUST * TRIM.get("Aghanim's Shard", (0, 0))[1]
        return max(worth, WISH) if wish and worth >= 40 else worth

    def edge(self, catalog, key, owned):
        """If the six main slots are full, this item replaces the weakest item: the value gap between the two. None if there is room."""
        if key == SHARD:
            return None
        bag = after(catalog, key, owned)
        rest = [k for k in bag if k != key and self.whole(catalog, k)]
        # its augments leave with it (18 Dec: Perseverance was to replace a Broom Handle that carried a legendary one)
        jewels = {k: sum(GEMS.get(gem, 0) for gem in gems) for (k, _), gems in zip(self.slots[:6], self.gems)}
        held = sorted((self.worth(catalog, k, alone=True) + jewels.get(k, 0) for k in rest), reverse=True)
        space = slots_left(catalog, owned)
        if len(held) < space or any(missing_parts(catalog, k, bag)[1] == 0 for k in self.parents(catalog, key) if k not in owned):
            return None  # it merges for free with the half in hand (Yasha on Sange): one slot for both
        return self.worth(catalog, key, alone=True) - held[space - 1]

    def whole(self, catalog, key):
        """An item that takes one of the six main slots. A component (Helm of Iron Will) waits in the backpack; Blink Dagger is used as it is."""
        item = catalog.items.get(key)
        return bool(item) and key != SHARD and (key == "item_blink" or bool(item["parts"]) or not self.parents(catalog, key))

    def parents(self, catalog, key):
        """Items in the hero's pool that are built from this item (Maelstrom -> Mjollnir)."""
        if not self.tree:
            for k, item in catalog.items.items():
                for p in item["parts"]:
                    self.tree.setdefault(p, set()).add(k)
        return self.tree.get(key, ())

    def twin(self, catalog, key, owned):
        """Vambrace needs two Bracers: while holding one, the column with the second is useful too."""
        return any(option.count(key) > owned.count(key) for k in self.parents(catalog, key) if k not in owned
                   for option in catalog.items[k]["options"])

    def act_when(self, need):
        """In which act this amount is reached."""
        money, n = self.gold or 0, self.round
        while money < need and n < economy.LAST:
            money += economy.income(n) or 1
            n = next((m for m in economy.SHOPS if m > n), economy.LAST)
        return economy.act_of(n)

    def steady(self, catalog, lines, gold, owned):
        """If a tooltip covered something in the same shop, uses the last clean reading."""
        shown = {key for key, _, _ in matcher.columns(catalog, lines)}
        state = (gold, tuple(sorted(owned)))
        if self.clean and self.clean[0] == state and shown < self.clean[1]:
            return self.clean[2]
        if shown:
            self.clean = (state, shown, lines)
        return lines

    def sharpest(self, lines, gold, owned):
        """If the shop has not changed, decide from the least flawed reading: when a tooltip covers a card or a price, the
        suggestion must not turn into something else (17 Dec: "Satanic" had flipped to "LIFE" and "REROLL" to "DONE" in two frames)."""
        def offers(read):
            panel, roll = read["augment_offer"], read["reroll"]
            return ({o["key"] for o in read["limited"]}, {str(panel["ability"])} if panel else set(),
                    {(roll["free"], roll["price"])} if roll["free"] or roll["price"] else set())
        # the cursor briefly covering the reroll button flipped "REROLL" to "FINISH" and back: the last valid reading in a shop holds
        same, roll = (self.round, gold, frozenset(c["key"] for c in self.read["columns"])), self.read["reroll"]
        if roll["line"] and (roll["free"] or roll["price"]):
            self.roll = same, roll
        elif self.roll and self.roll[0] == same:
            self.read["reroll"] = self.roll[1]
        state = (self.round, gold, tuple(sorted(owned)), self.lives, tuple(c["key"] for c in self.read["columns"]))
        if self.sharp and self.sharp[0] == state and len(self.sharp[1]["warnings"]) < len(self.read["warnings"]) \
                and all(new <= old for new, old in zip(offers(self.read), offers(self.sharp[1]))):
            self.read, self.view = self.sharp[1:]
        else:
            self.sharp = state, self.read, lines
        return self.view

    def stocked(self, count):
        """Is the shop readable? If the last column was bought too, no column remains but life, augment and reroll are still evaluated;
        if several columns vanish at once, the screen is covered."""
        bare = count or self.stock[0] == self.round and self.stock[1] <= 1
        if bare:
            self.stock = self.round, count
        return bool(bare)

    def full(self, catalog, owned):
        """Are the six main slots full?"""
        return sum(self.whole(catalog, k) for k in owned) >= slots_left(catalog, owned)

    def decide(self, *given, **more):
        """The move to show. A pin that was passed over stays up for a while if nothing else is left to do than saving gold."""
        self.passed, self.used = None, False
        move, pin = self.look(*given, **more), self.passed
        move = move and (self.make_room(given[0], move) or self.cash_in(given[0], move) or self.wear(given[0], move)) or move
        if move and move[0] == "reroll" and any(c["key"] and c["total"] is None for c in (self.read or {}).get("columns", ())):
            # a reroll cannot be undone: a column whose total is unread gets a few more frames (17 Dec: a payable Sange was rerolled away)
            if time.monotonic() - self.shown.setdefault((self.round, self.gold, "unread"), time.monotonic()) < PATIENCE:
                return None
        if move and move[0] == "save" and pin and time.monotonic() - self.shown[self.round, pin[2]] < LINGER:
            return pin
        return move

    def look(self, *given, **more):
        """In the first two acts the target may be missing from this shop (or there is none). Then "save gold", a reroll or a component for
        something that is not here is not the final word: the shop is looked at again with lower thresholds (17 Dec: blind judges over
        115 shops; "SAVE GOLD -> Tranquil Boots" while Tranquil Boots was not on sale was a mistake for both judges 3 times out of 3)."""
        move = self.decide_at(*given, **more)
        if not move or not self.read or self.round > 9 or self.pinned or matcher.choice_screen(given[2]):
            return move
        catalog = given[0]

        def again(bar):
            self.worthy = bar
            try:
                return self.decide_at(*given, **more)
            finally:
                self.worthy = WORTHY
        sold = {c["key"] for c in self.read["columns"]}
        here = any(k in sold or self.recipe_left(catalog, k) for k in self.goals)
        astray = move[0] == "buy" and "→" in move[2] and self.focus and self.focus not in sold and not self.recipe_left(catalog, self.focus)
        if move[0] in ("save", "reroll") and not here or astray:
            second = again(EASY)
            best = max((self.worth(catalog, k) for k, _ in self.best), default=0)
            if move[0] == "save" and self.stage == 1 and not (second and second[0] == "finish"):
                cheap = [o for o in self.read["limited"] if o["key"] in catalog.items and o["key"] not in self.skip and o["price"]
                         and o["price"] <= min(self.gold, TRINKET)
                         and self.edge(catalog, o["key"], self.owned) is None]
                if cheap:
                    return "buy", max(cheap, key=lambda o: self.worth(catalog, o["key"], alone=True))["line"], "BUY"
            if second and (second[0] == "finish" and (not astray or best >= EASIER) or move[0] == "save" and second[0] != "save"):
                return second
            button = self.read["reroll"]
            if move[0] == "save":
                second = again(LEAST)  # a pin is free: the best column that the next income will pay for
                cost = next((total for key, title, total in matcher.columns(catalog, self.view)
                             if second and title == second[1] and catalog.items[key]["cost"] >= 1400), None)
                if second and (second[0] == "finish" or second[0] == "pin" and cost and cost <= self.gold + self.coming()):
                    return second
                # the effect of a paid reroll with plentiful gold could not be measured (+1.0 ±1.9; 5,601 shops), but "save gold" did not
                # say what to save for
                if button["line"] and button["price"] and self.gold >= 20 * button["price"]:
                    return "reroll", button["line"], f"REROLL {button['price']}"
            move = self.decide_at(*given, **more)
        return move

    def recipe_left(self, catalog, key):
        """Are all its components held? Then it finishes in the "combine" row, without a column in the shop."""
        return all(catalog.items.get(p, {}).get("recipe") for p in missing_parts(catalog, key, self.owned)[0])

    def decide_at(self, catalog, hero, lines, gold, owned, lives, pinned=None, shard=None):
        """(kind, row, text) or None. kind: life | buy | finish | craft | pin | reroll | save | choice | sell.
        shard: Aghanim's Shard status reported by the game (None: unknown)."""
        owned = [*owned, SHARD] if shard and SHARD not in owned else owned
        self.view, self.owned, self.lives = lines, tuple(owned), lives
        if hero != self.hero:
            self.hero, self.pinned, self.insured = hero, [], set()
            self.aim_at(None)
        seen = economy.round_of(lines) or self.round
        seen = 10 if seen == 5 and 6 <= self.round <= 10 else seen  # the 2 in "YAN GÖSTERİ 2" (sideshow 2) may not be read
        if seen < self.round and seen in (1, 6, 11) and economy.act_of(seen) == economy.act_of(self.round):
            seen = self.round  # a title whose digit was dropped must not count back within the same act
        if seen == economy.LAST and 1 < self.round < 11:
            seen = self.round  # a half-drawn title ("SIRADAKi: ....") looked like the grand finale right after the first boss
        if seen != self.round or not self.brought:
            self.brought = tuple(owned)
        if seen != self.round:
            self.round = seen
            self.save()
        self.stage = economy.act_of(self.round)
        if lives is None and self.hearts[:2] == (self.round, gold):  # a tooltip covers the hearts: the last count in this shop holds
            lives = self.lives = self.hearts[2]
        self.hearts = self.round, gold, lives
        self.counted = self.counted if lives is None else lives
        if matcher.choice_screen(lines):
            self.gold = gold
            return self.choose(lines)
        seen = matcher.screen_gold(lines, gold)
        # mid-purchase: the game-reported gold/inventory and the screen are from different moments; do not decide from the mix, wait briefly
        apart = seen - gold if seen is not None and gold is not None else 0
        if apart < -50 or apart > 50 and any(abs(apart - (number(o[0]) or 0)) <= 1 for o in lines if o[2] > 300):
            self.mixed = self.mixed or time.monotonic()
            if time.monotonic() - self.mixed < MIXED:
                return None
        else:
            self.mixed = None
        self.gold, self.chance = gold if seen is None else seen, None
        gold = self.gold
        pins = pinned if isinstance(pinned, dict) else dict.fromkeys([pinned] if pinned else [], True)
        self.panel = bool(pins.get("augment"))
        lines = self.view = self.steady(catalog, lines, gold, owned)
        pinned = self.pinned = [k for k, _, _ in sorted(matcher.columns(catalog, lines), key=lambda c: c[2])
                                if pins.get(k) or k in self.pinned and pins.get(k) is None]
        ready = matcher.ready_columns(catalog, lines, owned)
        if gold is None or not self.stocked(len(matcher.columns(catalog, lines)) + len(ready)):
            return None
        try:
            self.read = reader.read_shop(catalog, hero, lines, gold, owned)
        except (ValueError, KeyError, IndexError, TypeError) as error:  # unexpected screen: continue without card details
            self.read = {"columns": [], "limited": [], "augment_offer": None, "craftable": [], "warnings": [repr(error)],
                         "reroll": {"free": 0, "price": None, "line": None}}
        self.hold_offers(gold, owned)
        lines = self.sharpest(lines, gold, owned)
        # the reading may have changed: title rows must come from it too, else the audit could not find the suggestion and silenced it
        shop = [c for c in matcher.columns(catalog, lines) if c[0] not in owned or self.twin(catalog, c[0], owned)]
        # the reader checks TOTAL against the cards and the recipe; the raw number can lose a digit (18 Dec: Sange "2.250" read as "250",
        # "FINISH -> Sange" was shown with 398 gold)
        checked = {c["key"]: c["total"] for c in self.read["columns"] if c.get("key") and c.get("total")}
        shop = [(key, title, checked.get(key, total)) for key, title, total in shop]
        shop += matcher.ready_columns(catalog, lines, owned)
        self.cheap = 1 + min(0, self.read.get("inflation") or 0) / 100  # Asmodeal's discount
        for offer in self.read["limited"] if shard is False else ():  # the game says "none": it is not sold, its price was just not read
            if offer["key"] == SHARD and not offer["price"]:
                offer["price"] = reader.cost_of(catalog.items[SHARD]["cost"], 0, self.read.get("inflation") or 0, 1)
        self.life = (self.read.get("life") or {}).get("price") or LIFE  # price on screen
        self.forget_bought(owned)
        if pins.get("sold") and self.read["augment_offer"]:  # not seen being bought (overlay just opened, other purchase between)
            self.read["augment_offer"]["price"] = None
        # the same for the offers below it: bought together with something else, the gold does not drop by exactly the price
        gone = {(o[0], o[2]) for o in pins.get("faded", ())}
        for offer in self.read["limited"]:
            if offer["line"] and (offer["line"][0], offer["line"][2]) in gone:
                offer["price"] = None
        final = self.round == economy.LAST  # no shop after this: leftover gold goes to waste
        # replays: entering the final with fewer than 2 lives wins 11-17 points less than others in the same state (the same test shows no
        # difference from 3-1 to 3-3). Teams start dropping out in act 3; a life bought earlier eats into items and does not reach the final
        # before a boss (BOSS_EVE): measured on replays that include the teams knocked out early (18 Dec)
        # the first frame of the last shop may not show the hearts yet: with fewer than two lives last seen, wait briefly for them rather
        # than show an item (18 Dec, Dark Seer 02:01:11: "FINISH -> Pipe" for one frame, then LIFE FIRST once the hearts were read)
        if final and lives is None and self.counted is not None and self.counted < 2 and gold >= self.life:
            if time.monotonic() - self.shown.setdefault((self.round, "hearts"), time.monotonic()) < MIXED:
                return None
        if lives is not None and gold >= self.life and (final and lives < 2 or lives == 0 and (
                self.stage == 3 or gold >= BOSS_EVE.get(self.round, 10 ** 9))):
            return "life", matcher.lives_line(lines), "LIFE FIRST"
        # the second life for the finale is worth more than the weakest item (finale with 2+ lives: +11 to +17 points; which item is finished
        # shows no measurable difference): if the gold falls short, the weakest main item is sold for it (18 Dec, Dark Seer: 753 gold,
        # 1 life, a 237 reroll was advised; both blind judges sold Wraps or Glimmer for two lives)
        sale = final and lives is not None and lives < 2 and gold < self.life and self.sell_for_life(catalog, owned, gold)
        if sale:
            return sale
        tool = None  # (price, move): bought before everything, unless the gold covers it together with the items that finish now
        for name in ALWAYS if self.round >= ALWAYS_FROM else ():
            line = next((o for o in lines if matcher.norm(name) == matcher.norm(o[0]) and not self.is_bought(o) and (o[0], o[2]) not in gone), None)
            price = line and next((number(o[0]) for o in lines
                                   if 0 < o[2] - line[2] < 80 and abs(o[1] - line[1]) < 130 and number(o[0])), None)
            if price and price <= gold:
                tool = price, ("buy", line, "BUY")
        stats = self.read["augment_offer"]
        # if the panel is bought, would the gold for an item that could finish now fall short
        clash = bool(stats and stats["price"]) and any(total and total <= gold < total + stats["price"] for _, _, total in shop)
        base_stats = stats and str(stats["ability"]).lower() == augments.STATS and stats["price"] and stats["price"] <= gold and self.free != 0 \
            and not final and self.round != 2
        cards = [c for c in self.cards(catalog) if not (c["key"] in self.skip and c["line"][1] > 1900)]
        held, stray = pinned, [] if final else [k for k in pinned if self.stray(catalog, k, owned)]
        pinned = [k for k in pinned if k not in stray]
        left = self.aim(catalog, shop, gold, owned, pinned)
        need = left.get(self.focus, 0)
        room = lives is not None and lives < 3 and matcher.lives_line(lines)
        pinned = [k for k in pinned if k not in self.insured]
        totals = {key: total for key, _, total in shop}
        dead = [] if final else [k for k in stray if k in totals] + self.dead(totals, pinned, gold)
        pinned = [k for k in pinned if k not in dead]
        self.best, self.cost = [], 0
        done = self.finish(catalog, lines, shop, cards, gold, owned, pinned)
        if base_stats:
            # an item the plan finishes now goes first (held-out shop: 950 for stats would have cost Sniper the Crystalys); the panel is
            # then pinned for the next shop (pin_panel). Only those: a column the plan would not buy does not hold the panel back (18 Dec:
            # the Shard column, not wanted, kept Item Base Stats off a fresh Daedalus)
            chosen, heavy = {key for key, _ in self.best}, 3 * stats["price"] <= gold  # with plenty of gold only a worthy or pinned one
            if self.round >= ALWAYS_FROM or not any(key in chosen and total and total <= gold < total + stats["price"] and (
                    not heavy or key in pinned or self.worth(catalog, key) >= self.worthy) for key, _, total in shop):
                tool = tool or (stats["price"], ("buy", stats["line"], "BUY"))
        if tool and not (done and self.cost + tool[0] <= gold):
            return tool[1]
        junk = final and self.junk(catalog, owned, gold)
        if junk and not (done and self.enough(catalog, lines, shop, cards, gold, owned, pinned, held, junk)):
            return junk
        due = {key: totals[key] for key in pinned if key in totals}
        if due != self.due:
            self.due = due
            self.save()
        # third life: no difference was measurable between buyers and non-buyers in the same state; an item that will finish comes before it
        if final and room and not done and gold >= self.life:
            return "life", matcher.lives_line(lines), "LIFE"
        # the player's pin outranks every calculation: if gold covers both, the pinned item's component comes first
        stock, mine = list(owned), {}  # a shared Blades of Attack (Armlet, Crystalys) goes to the leftmost pin, the other needs its own
        for key in (k for k, *_ in sorted(shop, key=lambda c: c[1][1]) if k in pinned):
            mine[key], stock = stock, after(catalog, key, stock)
        leaves = done and done[2][0] == "buy" and done[2][1][1] > 1900  # a limited offer: if the gold covers both, the pinned item can wait
        for key in pinned:
            # last shop: no component for an item that will not finish; find one that finishes, or leftover gold goes to the best component
            step = not final and totals.get(key, 0) > gold and self.part(catalog, key, cards, gold, mine[key], pinned, totals[key])
            if step and self.delays(catalog, key, step[0], gold, totals, pinned):
                continue
            if step and (not done or not leaves and done[0] not in pinned and step[0] + done[1] <= gold):
                self.aim_at(key)
                return step[1]
        # a far more valuable target that will be payable in the next shop is secured first: pinning is free, an unpinned column leaves
        if done and not final and self.focus not in (None, done[0], *pinned) and totals.get(self.focus, 0) > gold \
                and self.worth(catalog, self.focus) >= max(self.worthy, self.deal(catalog, done[0], done[1]) + OUTRANK):
            pin = self.pin(catalog, shop, gold - done[1], owned, pinned, need)
            if pin and pin[1] == next(title for k, title, _ in shop if k == self.focus) and not self.ignored(pin):
                return pin
        if done:
            return final and self.last_rerolls(catalog, shop, gold, owned, held) or done[2]
        if final:
            self.best, self.cost = [], 0
            search = self.last_rerolls(catalog, shop, gold, owned, held)
            if search:
                return search
        goal = min([totals[k] for k in pinned if k in totals] or [need])
        income = self.coming()
        spare = gold if final else self.spare(gold, goal)
        gift = self.souvenir(gold if not pinned else spare)
        if gift:
            return gift
        # a component that can be bought comes first: if the player did not pin, the suggestion got stuck there and gold sat idle
        step = not final and self.focus and self.part(catalog, self.focus, cards, gold, owned, pinned, need)
        if step:
            return step[1]
        if lives == 0 and room and self.round >= 6 and gold >= self.life and gold - self.life + income >= goal:
            return "life", matcher.lives_line(lines), "LIFE"
        pin = self.pin(catalog, shop, gold, owned, pinned, need)
        if pin and not self.ignored(pin):
            return pin
        if pin and self.round == 13 and not pinned:  # the player lets the target go: do not carry the gold past a useful augment
            spare, goal = gold, 0
        panel = not final and self.pin_panel(lines, gold)
        if panel and not self.ignored(panel):
            return panel
        # spare life, if it does not delay the target. Gold carries over to the last shop just like a life, but a third of the lives bought
        # are lost on the way; everyone gets 1 life at the end of an act anyway (rounds 4 and 9). Before the first boss with 0 lives and the
        # gold for one, buyers won 5.6 ±2.9 points less than the others in the same state (1,821 shops): items first
        if lives is not None and gold >= self.life and self.round not in (2, 3, 4) and (
                lives == 0 or lives == 1 and self.round == 13) and gold - self.life + income >= goal + 300 * lives:
            return "life", matcher.lives_line(lines), "LIFE"
        # component of the second target: only if both will finish in the next shop
        for key in self.goals[1:4]:
            step = need + left[key] <= gold + income and self.part(catalog, key, cards, spare, owned, pinned, left[key])
            if step:
                return step[1]
        # before 3-3, slots full, no target: the last shop's gold is already more than enough for lives and the augment search.
        # Buying the augment now makes it useful for one more round (17 Dec: 2,220 gold sat idle)
        sated = self.round == 13 and not pinned and self.full(catalog, owned) and not any(
            left[k] + 2 * self.life <= gold + income for k in self.goals[:3])
        extra = self.extra(spare, .6 if sated else 1, 0 if clash else gold)
        if extra:
            return extra
        if sated:
            self.best, self.cost = [], 0
            search = self.last_rerolls(catalog, shop, gold, owned, held)
            if search:
                return search
        useless = not final and self.open_panel(lines, gold)
        if useless:
            return useless
        for key in dead:  # can no longer be paid for in this match: once unpinned, the next shop shows a new offer in that spot
            move = "pin", next(title for k, title, _ in shop if k == key), "UNPIN → " + catalog.items[key]["name"]
            if not self.ignored(move):
                return move
        again = not final and self.again(catalog, shop, gold, owned, pinned, goal)  # in the final shop last_rerolls handles it
        if again:
            return again
        if room and lives == 0 and spare >= self.life + 300:  # gold idle, no lives
            return "life", matcher.lives_line(lines), "LIFE"
        idle = not final and gold >= IDLE and len(owned) < 9 and self.idle(catalog, shop, cards, gold, owned, totals, left)
        if idle:
            return idle
        if final and not self.full(catalog, owned):  # leftover gold is wasted: if a main slot is free, the component with the most stats
            # a loose component holds a slot too (17 Dec: next to a loose Reaver a Ring of Health could only go to the backpack, where it
            # does nothing): the new one must beat the weakest of the six
            space = slots_left(catalog, owned)
            held = sorted((catalog.items[k]["cost"] for k in owned if k in catalog.items and k != SHARD), reverse=True)[:space]
            floor = held[-1] if len(held) == space else 0
            spend = [c for c in cards if c["price"] <= gold and c["base"] + c["augment"] > c["penalty"] + floor]
            if spend:
                return "buy", max(spend, key=lambda c: c["base"] + c["augment"] - c["penalty"])["line"], "BUY"
        # do not say "save gold" without naming the target; an unpinned column stays in the next shop with 1% chance, so do not name it
        # a target whose components are all held finishes in the combine row and needs no column; a target that would use up a component
        # of a better-ranked one is not named (18 Dec: Tiara bought for Octarine Core, then "SAVE GOLD -> Bloodstone" on its Soul Booster)
        rival = lambda k: any(missing_parts(catalog, g, after(catalog, k, owned))[1] > missing_parts(catalog, g, owned)[1]
                              for g in self.goals[:self.goals.index(k)])
        wait = next((k for k in self.goals if (k in held or k not in totals or self.recipe_left(catalog, k)) and not rival(k)), None)
        aim = wait and " → " + catalog.items[wait]["name"] or ""
        return "save", matcher.gold_line(lines), "DONE" if final else "SAVE GOLD" + aim  # gold is useless after the final shop

    def make_room(self, catalog, move):
        """Six full slots: a new item would lie in the backpack, where it does nothing. The weakest item is sold first, so the new one
        lands in its place (17 Dec: Desolator was advised next to a Null Talisman and the player saw no slot for it)."""
        main, owned = self.slots[:6], list(self.owned)
        if move[0] not in ("finish", "buy") or len(main) < 6 or not all(key for key, _ in main):
            return None
        names = {matcher.norm(item["name"]): key for key, item in catalog.items.items() if not item["recipe"]}
        key = names.get(matcher.norm(move[2].split("→")[-1] if move[0] == "finish" else move[1][0]))
        if not key or key in owned or not self.whole(catalog, key):
            return None
        bag = after(catalog, key, owned)
        if any(owned.count(k) > bag.count(k) for k, _ in main):
            return None  # it is built from something in the slots: that slot becomes free
        for other, step in self.best:  # two Bracers into a Vambrace, paid for anyway: that opens the slot without a sale
            if other != key and sum(after(catalog, other, owned).count(k) for k in {k for k, _ in main} | {other}) < len(main):
                return None if self.ignored(step) else step
        for goal in dict.fromkeys((self.focus, *self.due, *self.goals[:2])):
            bag = after(catalog, goal, bag) if goal and goal != key else bag  # what stays in here is not a part of a target
        # the half that merges for free with the new item is not for sale (Sange next to a Yasha being bought: Sange and Yasha, one slot)
        bag = [k for k in bag if not any(k in catalog.items[parent]["parts"] and not missing_parts(catalog, parent, after(catalog, key, owned))[1]
                                         for parent in self.parents(catalog, key))]
        gems = self.gems if len(self.gems) >= 6 else [()] * 6
        spare = [(self.worth(catalog, k, alone=True) + sum(GEMS.get(gem, 0) for gem in gems[i]), i) for i, (k, _) in enumerate(main)
                 if k in bag and self.whole(catalog, k) and k in self.brought]
        value, i = min(spare, default=(SCRAP + 1, 0))
        if value > SCRAP or self.worth(catalog, key, alone=True) <= value:
            return None
        weak, (x, y, w, h) = main[i]
        since = self.shown.setdefault((self.round, "room", weak, key), time.monotonic())
        if time.monotonic() - since > LINGER:  # not sold: the player keeps it, on with the purchase
            return None
        return "sell", [catalog.items[weak]["name"], x, y, w, h], "SELL → " + catalog.items[key]["name"]

    def cash_in(self, catalog, move):
        """A weak item whose resale closes the gap finishes the target in this shop instead of the next one. (17 Dec: Daedalus was 233 gold
        short next to a Null Talisman; two judges chose the sale, worth a quarter of the hero's damage for one round.)"""
        if not self.slots or move[0] not in ("buy", "save", "pin", "reroll", "life") or self.round == economy.LAST or move[2].startswith("LIFE FIRST"):
            return None
        totals = {c["key"]: c["total"] for c in (self.read or {}).get("columns", ()) if c["key"]}
        gems = self.gems if len(self.gems) >= len(self.slots) else [()] * len(self.slots)
        for goal in dict.fromkeys((*self.pinned, self.focus)):
            if goal not in catalog.items or goal in self.owned or self.worth(catalog, goal) < WORTHY:
                continue
            total = totals.get(goal) or self.recipe_left(catalog, goal) and missing_parts(catalog, goal, self.owned)[1]
            if not total or total <= self.gold:
                continue
            # no sale for it while a column worth more is payable as it is (both blind judges: Soul Booster, 2,800 of 3,386, over selling
            # a filler to rush the 264-short Spell Prism)
            if any(k != goal and k in catalog.items and t and t <= self.gold and self.worth(catalog, k) > self.worth(catalog, goal) for k, t in totals.items()):
                continue
            bag = after(catalog, goal, list(self.owned))
            # one round earlier (two if the next income does not pay either) against losing the item for good: about three rounds, or one
            # when the slots are full and it would leave soon anyway
            gain = self.worth(catalog, goal) * min(1, missing_parts(catalog, goal, self.owned)[1] / catalog.items[goal]["cost"] + .2)  # .2: what
            # is held now works worse than its price once it is combined (Crystalys in Daedalus)
            gain *= 1 if total <= self.gold + self.coming() else 2
            limit = min(SCRAP, gain / (1 if self.full(catalog, self.owned) else 3))
            spare = [(value, i) for i, (key, _) in enumerate(self.slots[:9]) if key in bag and key in self.brought and self.whole(catalog, key)
                     and (value := self.worth(catalog, key, alone=True) + sum(GEMS.get(gem, 0) for gem in gems[i])) <= limit
                     and self.gold + RESALE * catalog.items[key]["cost"] >= total]
            if not spare:
                continue
            key, (x, y, w, h) = self.slots[min(spare)[1]]
            if time.monotonic() - self.shown.setdefault((self.round, "cash", key, goal), time.monotonic()) > LINGER:
                return None  # not sold: the player keeps it
            return "sell", [catalog.items[key]["name"], x, y, w, h], "SELL → " + catalog.items[goal]["name"]
        return None

    def wear(self, catalog, move):
        """What lies in the backpack gives nothing: it changes places with the weakest thing in the six slots. A loose component counts by its
        price (17 Dec: a 1,200 gold Point Booster lay there through a boss next to a Null Talisman)."""
        if move[0] != "save" or len(self.slots) < 9:
            return None
        gems = self.gems if len(self.gems) >= 9 else [()] * 9

        def value(i):
            key = self.slots[i][0]
            whole = key in catalog.items and self.whole(catalog, key)
            base = self.worth(catalog, key, alone=True) if whole else catalog.items[key]["cost"] / 50 if key in catalog.items else 99  # not from the shop: stays
            return base + sum(GEMS.get(gem, 0) for gem in gems[i]) if key else -1
        waits = [i for i in range(6, 9) if self.slots[i][0] in catalog.items and self.slots[i][0] != SHARD]
        best, weak = max(waits, key=value, default=None), min(range(6), key=value)
        if best is None or value(best) < value(weak) + OUTRANK:
            return None
        (key, (x, y, w, h)), out = self.slots[best], self.slots[weak][0]
        if time.monotonic() - self.shown.setdefault((self.round, "wear", key, out), time.monotonic()) > LINGER:
            return None
        name = catalog.items[out]["name"] if out in catalog.items else ""
        return "swap", [catalog.items[key]["name"], x, y, w, h], "SWAP → " + name if name else "MOVE UP"

    def junk(self, catalog, owned, gold):
        """Final shop: sell an item outside the best six that will not go into any finished item. (17 Dec: the Morbid Mask
        sold at 1,417 completed Watcher's Gaze, which was 310 gold short.) The sale returns 75% of the price paid, augment included.
        Looking only at the bag is not enough: when the slots are full, a newly bought good item also lands in the bag."""
        bag = list(owned)
        for key, _ in self.best:
            bag = after(catalog, key, bag)
        # the best six of what is held AFTER the purchases stay (two components that combine free a slot for the boots)
        best = sorted((k for k in bag if k in catalog.items and k != SHARD),
                      key=lambda k: -self.worth(catalog, k, alone=True) - catalog.items[k]["cost"] / 1000)[:slots_left(catalog, owned)]
        needed = best + [k for key, _ in self.best for k in owned if k not in after(catalog, key, owned)]
        held = sorted(((self.worth(catalog, key, alone=True) + catalog.items[key]["cost"] / 1000, i) for i, (key, _) in
                       enumerate(self.slots[:9]) if key in catalog.items and key in owned and key != SHARD), reverse=True)
        for _, i in held[slots_left(catalog, owned):][::-1]:
            key, box = self.slots[i]
            if key not in needed and key in self.brought:  # do not sell what was bought in this shop
                x, y, w, h = box
                return "sell", [catalog.items[key]["name"], x, y, w, h], "SELL"
        return None

    def sell_for_life(self, catalog, owned, gold):
        """Final shop, under two spare lives, gold short of one: the weakest main item (augments counted) whose resale pays the life."""
        gems = self.gems if len(self.gems) >= 6 else [()] * 6
        spare = [(self.worth(catalog, key, alone=True) + sum(GEMS.get(gem, 0) for gem in gems[i]), i) for i, (key, _) in enumerate(self.slots[:6])
                 if key in catalog.items and key != SHARD and key in owned and key in self.brought and self.whole(catalog, key)
                 and gold + RESALE * catalog.items[key]["cost"] >= self.life]
        if not spare:
            return None
        key, (x, y, w, h) = self.slots[min(spare)[1]]
        if time.monotonic() - self.shown.setdefault((self.round, "life", key), time.monotonic()) > LINGER:
            return None  # not sold: the player keeps it
        return "sell", [catalog.items[key]["name"], x, y, w, h], "SELL → LIFE"

    def enough(self, catalog, lines, shop, cards, gold, owned, pinned, held, junk):
        """Would the sale change nothing yet? Then what already fits the gold is bought first and the sale waits."""
        before = set(self.insured), dict(self.shown), self.best, self.cost
        search = self.last_rerolls(catalog, shop, gold, owned, held)
        self.insured, self.shown = before[:2]
        sold = next(k for k, _ in self.slots if k in catalog.items and catalog.items[k]["name"] == junk[1][0])
        self.finish(catalog, lines, shop, cards, gold + .75 * catalog.items[sold]["cost"], owned, pinned)
        same = {k for k, _ in self.best} == {k for k, _ in before[2]}
        self.best, self.cost = before[2:]
        return same and not search

    def coming(self):
        """Gold expected until the next shop. Dying without a spare life is billed: the price of a life leaves the purse by itself. 43% of the
        players who left a shop with no life arrived at the next one short by exactly that (8,872 shops; 0% of those with two or more)."""
        return economy.income(self.round) - BILLED * self.life * (self.lives == 0)

    def spare(self, gold, goal):
        """Gold that does not delay the target. If it cannot be paid in the next shop even with everything saved, the one after that
        counts (17 Dec: 1,206 gold lay idle for a 3,200 Desolator that only act 2 could pay for)."""
        money, n = gold + self.coming(), self.round
        while money < goal and n < economy.LAST - 1:
            n = next(m for m in economy.SHOPS if m > n)
            money += SURE * economy.income(n)
        return min(gold, money - goal)

    def purse(self, gold):
        """Gold left for items until the end of the match: optimistic income, minus the lives needed to enter the final with 2 lives
        (on average 0.4 lives are spent per round)."""
        lives = {0: 2, 1: 1.4, 2: .5, 3: .1}.get(self.lives, 1.4)
        return gold + 1.1 * sum(economy.income(n) for n in economy.SHOPS if self.round <= n < economy.LAST) - lives * self.life

    def stray(self, catalog, key, owned):
        """An item the player pinned that is useless for this hero. A pin outranks every calculation, so it made the player buy
        components for Black King Bar, whose value on Dark Seer is 0 (17 Dec: blind audit over 48 shops)."""
        have = 1 - missing_parts(catalog, key, owned)[1] / catalog.items[key]["cost"]
        return key in self.skip or bool(book(self.hero)) and max(self.worth(catalog, key), self.worth(catalog, key, 3)) * (1 + max(0, have)) < STRAY

    def dead(self, totals, pinned, gold):
        """Last three shops: pins that cannot all be paid for. (17 Dec: two pins worth 7,398 gold were carried into the final shop,
        neither could be bought, and they blocked two new offers.) The target and those with less remaining are kept first."""
        if self.round < 12:
            return []
        purse, out = self.purse(gold), []
        for key in sorted((k for k in pinned if k in totals), key=lambda k: (k != self.focus, totals[k])):
            if totals[key] <= purse:
                purse -= totals[key]
            else:
                out.append(key)
        return out

    def idle(self, catalog, shop, cards, gold, owned, totals, left):
        """Idle gold that delays no target: a cheap item that finishes now, or a component of the target. Selling returns 75%."""
        reach = gold + self.coming()
        goals = [left[k] for k in self.goals if k in left and left[k] <= reach] + [totals[k] for k in self.pinned if k in totals]
        options = []
        for key, title, total in shop:
            if key in self.skip:
                continue
            edge = self.edge(catalog, key, owned)  # if the slots are full, it must be clearly better than the weakest item
            if edge is None or edge >= UPGRADE:
                options.append((catalog.items[key]["cost"], self.worth(catalog, key), total, ("finish", title, "FINISH → " + catalog.items[key]["name"])))
        wanted = {p for k in self.goals[:2] if left[k] <= reach for p in missing_parts(catalog, k, owned)[0]}
        for card in cards:
            if card["key"] in wanted and card["line"][1] < 1900 and card["penalty"] < 200:
                options.append((card["base"], self.worthy, card["price"], ("buy", card["line"], "BUY")))
            elif card["line"][1] > 1900 and card["price"] <= TRINKET and self.edge(catalog, card["key"], owned) is None:
                options.append((card["base"], self.worth(catalog, card["key"], alone=True), card["price"], ("buy", card["line"], "BUY")))
        good = [(base * (.6 + worth / 100) - (price - .75 * base), move) for base, worth, price, move in options
                if price <= gold and worth >= 25 and not any(reach - price < goal <= reach for goal in goals)]
        best = max(good, key=lambda g: g[0], default=(0, None))
        return best[1] if best[0] > 0 else None  # a 1,434 Bracer with a legendary augment is not worth even idle gold

    def forget_bought(self, owned):
        """Something bought from the right panel is not deleted, only faded. If gold dropped by exactly its price, it was bought."""
        offers = [o for o in [self.read["augment_offer"], *self.read["limited"]] if o and o["price"] and o["line"]]
        before, state = self.last, (self.round, self.gold, sorted(owned))
        if before and before[0][0] == self.round and before[0][2] == state[2]:
            self.bought |= {(self.round, line[0], line[2]) for price, line in before[1] if price == before[0][1] - self.gold}
        self.last = state, [(o["price"], o["line"]) for o in offers]
        for offer in offers:
            if self.is_bought(offer["line"]):
                offer["price"] = None

    def hold_offers(self, gold, owned):
        """An offer under the mouse is misread ("NULL A"): while nothing was bought, its last clean reading in the same place holds."""
        state = self.round, gold, sorted(owned)
        old = self.offers[1] if self.offers and self.offers[0] == state else []
        for i, offer in enumerate(self.read["limited"]):
            clean = next((o for o in old if offer["line"] and abs(o["line"][2] - offer["line"][2]) < 40), None)
            if clean and not (offer["key"] and offer["price"]):
                self.read["limited"][i] = {**clean, "line": offer["line"]}
        self.offers = state, [dict(o) for o in self.read["limited"] if o["key"] and o["price"] and o["line"]] or old

    def is_bought(self, line):
        """Same round, same place, same name (apart from OCR letter differences)."""
        return any(n == self.round and abs(y - line[2]) < 50 and SequenceMatcher(None, text, line[0]).ratio() > .7
                   for n, text, y in self.bought)

    def ignored(self, move):
        """If the same pin suggestion has stayed up in this shop for PATIENCE seconds, the player does not want it: go to the next move."""
        mark = (self.round, move[2])
        over = time.monotonic() - self.shown.setdefault(mark, time.monotonic()) > PATIENCE
        self.passed = self.passed or (move if over else None)
        return over

    def aim(self, catalog, shop, gold, owned, pinned):
        """Ranks the targets (self.goals), makes the first the focus; returns {item: remaining amount}."""
        left = {key: total for key, _, total in shop}
        for key, item in catalog.items.items():
            if item["recipe"] or key in left or key in owned or not set(item["parts"]) & set(owned):
                continue
            need = missing_parts(catalog, key, owned)[1]
            if need <= item["cost"] * .5:  # not in the shop but half of it is in hand
                left[key] = need
        ranked = []
        for key, need in left.items():
            if key in self.skip:
                continue
            # value depends on the act the item will be completed in; held components make every remaining gold more efficient
            worth = self.worth(catalog, key, self.act_when(need)) * (.8 if key == SHARD and need > SHARD_DEAR else 1)
            lack = missing_parts(catalog, key, owned)[1]
            have = max(0, 1 - lack / catalog.items[key]["cost"])
            # a held component lifts a weak item only if the remainder is cheap (no 2,000-gold Sange and Yasha just because Sange is held)
            if key not in pinned and worth * max(1, self.tainted(catalog, key)) * (1 + have * (have > .15)) < self.worthy * (1 if worth >= self.worthy or lack <= 1500 else 1.3):
                continue
            edge = self.edge(catalog, key, owned)
            if edge is not None and edge < UPGRADE and key not in pinned:
                continue
            worth = worth if edge is None else max(0, edge)
            # the penalty only affects the order: when it counted toward the threshold, good targets dropped out and the player had none
            score = (worth * self.tainted(catalog, key) + PINNED * (key in pinned) + 15 * (key == self.focus)) * (1 + have)
            near = need <= gold + self.coming()  # it finishes in the next shop anyway: distance matters less
            ranked.append((score * .5 ** (max(0, need - gold) / FADE[near]), key))
        self.goals = [key for _, key in sorted(ranked, reverse=True)]
        self.aim_at(self.goals[0] if self.goals else None)
        return left

    def where(self):
        """The (act, round within the act) that augments.py expects."""
        return self.stage, self.round - (self.stage - 1) * 5

    def cost_of(self, penalties):
        return TOLL * sum(augments.penalty_cost(self.hero, p["stat"], p["amount"], self.where()) or 0 for p in penalties
                          if not (self.capped and str(p["stat"]).strip().lower() == "health"))

    def tainted(self, catalog, key):
        """Value factor of the shop column, 0.4-1.5: the penalties and the augments on its cards travel with the item."""
        toll = sum(self.cost_of(c["penalties"]) for column in self.read["columns"] if column["key"] == key
                   for c in column["cards"] if not c["owned"])
        gain = sum(self.bonus(c["augment"]) for column in self.read["columns"] if column["key"] == key
                   for c in column["cards"] if not c["owned"] and c.get("augment"))
        return max(.4, min(1.5, 1 + (BLESSING * gain - toll) / catalog.items[key]["cost"]))

    def bonus(self, augment):
        return augment and augments.augment_value(self.hero, augment["ability"], augment["stat"], augment["amount"],
                                                  augment["rarity"], self.where(), self.owned) or 0

    def cards(self, catalog):
        """The reader's cards (verified against the total) + limited time item offers."""
        found = [{"key": c["key"], "line": c["line"], "price": c["price"], "base": c["base"], "discount": c["discount"],
                  "penalty": self.cost_of(c["penalties"]), "augment": self.bonus(c["augment"])}
                 for column in self.read["columns"] for c in column["cards"] if c["price"] and not c["owned"] and c["line"]]
        return found + [{"key": o["key"], "line": o["line"], "price": o["price"], "base": catalog.items[o["key"]]["cost"],
                         "discount": True, "penalty": 0, "augment": 0}
                        for o in self.read["limited"] if o["key"] in catalog.items and o["price"]]

    def relic(self, name):
        """The value of a souvenir on sale. Midas Tonic drops 2-5 gold per kill: it does not earn back its 3,000 gold in act 3 and is
        worthless before the finale (17 Dec, marked five times in the last shop); free rerolls need another shop too."""
        late = name == "Razzil's Midas Tonic" and self.stage == 3 or name in ("Shopkeeper's Favor", "Shopkeeper Voucher") and self.round == economy.LAST
        return 0 if late else table(self.hero).get("souvenirs", {}).get(name, 0)

    def souvenir(self, budget):
        """Souvenir in the shop: in 3 million games, those who passed on it won less with the same gold."""
        offers = [(self.relic(o["name"]), o) for o in self.read["limited"]
                  if o["kind"] == "souvenir" and o["price"] and o["price"] <= budget]
        value, offer = max(offers, key=lambda o: o[0], default=(0, None))
        return offer and value >= 45 and ("buy", offer["line"], "BUY") or None

    def extra(self, spare, bar=1, gold=0):
        """Single augment, Cleanser and souvenir: if the gold value exceeds the price (bar times it)."""
        options = []
        panel = self.read["augment_offer"]
        # not in the first shop: those who bought one there won 4.7 ±2.3 points less than those who bought parts, 4.0 ±2.5 less than those who
        # bought nothing, in both halves of the matches (685 against 7,511; from the second shop on no difference, 18 Dec)
        if panel and panel["price"] and self.free != 0 and self.round != 2:
            # in acts 1 and 2, with ample gold, an ability augment wins games even when "worth" only half its price (+4 ±1.2 per purchase)
            ample = self.round < ALWAYS_FROM and 3 * panel["price"] <= gold and str(panel["ability"]).lower() in {
                name.lower() for name in table(self.hero).get("augments", {})}
            options.append((self.bonus(panel) - self.cost_of(panel["penalties"]), panel, min(bar, .5) if ample else bar))
        for offer in self.read["limited"]:
            if offer["kind"] == "cleanser" and self.red != 0 or offer["kind"] == "upgrader" and not self.is_bought(offer["line"]):
                options.append((augments.tool_value(self.hero, offer["kind"], self.where()) or 0, offer, bar))
            elif offer["kind"] == "souvenir" and offer["price"]:
                score = self.relic(offer["name"])
                options.append((offer["price"] / (1 - reader.ACCOUNT["sale"] / 100) * score / 60, offer, bar))
        good = [(value - o["price"], o) for value, o, least in options if o["price"] and o["price"] <= spare
                and value > (0 if self.round == economy.LAST else least * o["price"])]  # in the final shop gold has nothing else to do
        return good and ("buy", max(good, key=lambda g: g[0])[1]["line"], "BUY") or None

    def again(self, catalog, shop, gold, owned, pinned, goal):
        """Reroll: if the average gain in the simulator exceeds its cost. If the price is not visible, from the formula."""
        button = self.read["reroll"]
        if not button["line"]:
            return None
        if button["price"]:
            self.paid = economy.paid_rerolls(self.round, button["price"] / self.cheap)
        elif not button["free"]:  # text unreadable: price from the formula
            button = {**button, "price": int(self.cheap * economy.reroll_price(self.round, self.paid))}
        # gold for a target two shops away is not needed now (17 Dec: two free rerolls were held back for a far Apex while the same gold
        # was offered to Vampire Fangs; the reroll then showed Yasha, the missing half of Sange and Yasha)
        reserved = gold - max(0, self.spare(gold, goal)) if goal > gold and self.round < economy.LAST else 0
        self.chance = reroll.value(catalog, self.wanted(catalog), self.hero, owned, gold, self.round,
                                   [k for k, _, _ in shop], pinned, reserved, button["price"] or 0, button["free"],
                                   self.paid, 1 + (self.read.get("inflation") or 0) / 100)
        # in act 3 a heap of useless gold is rerolled: no measurable harm or gain (+1.4 ±2.0), costs at most 8% of the idle gold;
        # 81% of players do this
        if self.stage == 3 and button["price"] and not button["free"] and gold - reserved >= HEAP * button["price"]:
            return "reroll", button["line"], f"REROLL {button['price']}"
        # the gain of an early paid reroll could not be measured (act 1 -2.4 ±2.5); the free reroll helps more in act 3 (+2.4 ±0.9)
        # the last free reroll spent in act 1 with nothing payable: 5 ±2.5 points less than leaving the shop with it, in every gold band
        # (593 against 2,877 shops; the first of the two is neutral, 18 Dec)
        if self.stage == 1 and button["free"] == 1:
            return None
        spoils = button["free"] and not reroll.LATER[self.stage]  # in act 3 the free reroll would be wasted: even a small gain is worth it
        if self.chance > (reroll.MARGIN / 3 if spoils else reroll.MARGIN * reroll.EARLY[self.stage]):
            return "reroll", button["line"], "REROLL" if button["free"] else f"REROLL {button['price']}"
        return None

    def last_rerolls(self, catalog, shop, gold, owned, held):
        """Final shop: pin what will be bought, then reroll; the free reroll and leftover gold are useless afterward."""
        button, keys = self.read["reroll"], [k for k, _ in self.best]
        columns = {k: title for k, title, _ in shop}
        if not button["line"] or any(move[0] == "craft" or k not in columns for k, move in self.best):
            return None  # combine first; the right-hand offer or a single component cannot be pinned
        if not button["free"] and not button["price"]:
            return None
        price = 0 if button["free"] else button["price"]
        # the right-hand augment is deleted on reroll but pinning it is free: buying it first eats the money for the item that will appear
        # (17 Dec: with the 1,440 augment bought first, Watcher's Gaze would have been 333 gold short). Limited time offers stay anyway
        offer, head = self.read["augment_offer"], matcher.panel_head(self.view)
        value = offer and offer["price"] and self.free != 0 and self.bonus(offer) - self.cost_of(offer["penalties"]) or 0
        scroll = value > 0 and (offer["price"], value)

        def chance(have, money, shown, kept, held):
            return reroll.swap(catalog, self.wanted(catalog), self.hero, have, money, shown, kept, price, self.free != 0, scroll, held)
        gain, keep = chance(owned, gold, list(columns), keys, False), False
        if scroll and (head or self.panel):
            gain, keep = max((gain, False), (chance(owned, gold, list(columns), keys, True), True))
        if gain <= LAST_GAIN:
            return None
        if keep and not keys and scroll[0] <= gold and (scroll[0] <= .15 * gold or reroll.swap(
                catalog, rows(self.hero), self.hero, owned, gold - scroll[0], list(columns), [], price, self.free != 0) >= gain - 1):
            return None  # the same for the augment, above all a cheap one: pinned, it blocks the only place where a new augment can appear
        if keys:  # if buying first and then rerolling is at least as good: the pin must not block the spot of a new offer
            have = owned
            for key in keys:
                have = after(catalog, key, have)
            if chance(have, gold - self.cost, [k for k in columns if k not in keys], [], keep) >= .6 * gain:  # JUDGMENT: fewer clicks, sure gain
                return None
        for key in keys:
            move = "pin", columns[key], "PIN → " + catalog.items[key]["name"]
            if key not in held:
                self.insured.add(key)
                return None if self.ignored(move) else move
        if keep and not self.panel:
            move = "pin", [head[0], head[1], head[2], head[3] + 45, head[4]], "PIN → " + offer["ability"]
            return None if self.ignored(move) else move
        for key in held:  # a pin that can no longer be bought needlessly blocks the spot of a new offer
            move = "pin", columns.get(key), "UNPIN → " + catalog.items[key]["name"]
            if key not in keys and key in columns and not self.ignored(move):
                return move
        useless = not keep and self.open_panel(self.view, gold - self.cost)
        if useless:
            return useless
        move = "reroll", button["line"], "REROLL" if button["free"] else f"REROLL {button['price']}"
        return None if self.ignored(move) else move

    def bar(self, key):
        """The value a limited time offer must exceed. In act 1 and before 3-1, those who took these offers won less;
        in the last three shops, more. The lower threshold tried when there is no target does not apply: offers are random, not a plan."""
        if self.round == 11 or self.stage == 1:
            return WORTHY + 12
        return WORTHY - 5 * (self.round >= 12)

    def finish(self, catalog, lines, shop, cards, gold, owned, pinned):
        """Items that finish now: the most valuable set that fits the gold, the best of it first."""
        offers, ways = {}, {}

        def offer(key, price, move, gems=0):
            if price <= gold and key not in self.skip:
                ways.setdefault(key, []).append((price, gems, move))
                if key not in offers or price < offers[key][0]:
                    offers[key] = (price, move)
        name = {key: item["name"] for key, item in catalog.items.items()}
        gems = lambda card: (card["augment"] or 0) - (card["penalty"] or 0)
        inside = {column["key"]: [card["line"] for card in column["cards"] if not card["owned"]] for column in (self.read or {}).get("columns", ())}
        for key, title, total in shop:
            offer(key, total, ("finish", title, "FINISH → " + name[key]), sum(gems(card) for card in cards if card["line"] in inside.get(key, ())))
        for key, price, line in matcher.craftable(catalog, lines, owned, craft_pool(catalog, self.hero)):
            offer(key, price, ("craft", line, "COMBINE → " + name[key]))
        for card in cards:
            if card["key"] in owned and card["line"][1] > 1900:
                continue
            if card["line"][1] > 1900 and self.deal(catalog, card["key"], card["price"]) >= self.bar(card["key"]):  # limited time offer, whole item
                offer(card["key"], card["price"], ("buy", card["line"], "BUY"))
            for key, item in catalog.items.items():  # an item whose only missing piece is this card
                if not item["recipe"] and key not in owned and card["key"] in item["parts"] and self.fits(catalog, key, card["key"]) \
                        and missing_parts(catalog, key, owned)[0] == [card["key"]]:
                    offer(key, card["price"], ("buy", card["line"], "BUY → " + name[key]), gems(card))
        scored, above, wishes, final = [], set(), set(), self.round == economy.LAST
        for key, (price, move) in offers.items():
            # the target is finished despite its penalty, not left half-built
            blend = max(self.tainted(catalog, key), 1 if key == self.focus else 0) if move[0] == "finish" else 1
            # the wish lets the Shard in, but against an item that finishes with the same gold its real value counts (17 Dec: both blind
            # judges wanted Power Treads before the first rounds when the gold covered only one of the two)
            wished, worth = (blend * self.deal(catalog, key, price, wish) for wish in (True, False))
            saved = max(0, 1 - price / catalog.items[key]["cost"])
            if final:  # leftover gold will be wasted: the measure is the item's net power in the final
                gain, edge = reroll.last_net(catalog, rows(self.hero), key, owned)[1], self.edge(catalog, key, owned)
                # an expensive item worth less on this hero than the weakest one held (Octarine Core replacing Desolator) is no gain
                if gain > 0 and (edge is None or edge >= 0):
                    # ranked by its value on this hero, not by the price-weighted gain: where the two disagree, buyers of the price-weighted
                    # pick won 5.0 ±2.4 points less (503 against 745 of 5,571 last shops; 18 Dec: Scepter over Crystalys on Legion)
                    scored.append(((self.worth(catalog, key, alone=True) if edge is None else edge) * (1.2 if key in pinned else 1), price, key, move))
                continue
            # completed for free (all components held, recipe costs nothing): players completed 323 of 326 columns
            if price and key not in pinned and key not in self.goals[:2] and wished < self.worthy and worth * (1 + saved) < 1.3 * self.worthy:
                continue  # mostly paid for: finished even at a lower value. The first targets would otherwise be bought card by card
            edge = self.edge(catalog, key, owned)
            if price and edge is not None and edge < UPGRADE:
                continue
            wishes |= {key} if worth < self.worthy <= wished else set()  # let in by the wish alone: it does not push a finished item back
            worth = worth if edge is None else edge
            rest = after(catalog, key, owned)  # only the copy used is consumed: with two Blades of Attack, one remains
            keep = pinned if price or not self.focus else [*pinned, self.focus]
            robbed = [p for p in keep if p != key and missing_parts(catalog, p, rest)[1] > missing_parts(catalog, p, owned)[1]]
            # it eats a component of a pinned item (if free, of the target too): only if clearly more valuable and if the pinned item,
            # whose pin holds, is payable in the next shop (Satanic could finish for 2,172, but Morbid Mask was kept for Mask of Madness)
            if any(p in offers and offers[p][0] >= price > 0 for p in robbed):
                continue  # the pinned item finishes now and puts more gold to work: it goes first, then this column is pinned
            # with every component in hand only the recipe is paid and they start working now: the pinned item may then wait longer
            # (17 Dec: Crystalys was 200 gold away, its Claymore was kept for the pinned Satanic and the gold went to a life)
            if robbed and not (price and all(p in pinned and worth >= self.worth(catalog, p) + OUTRANK and (
                    move[0] == "craft" or missing_parts(catalog, p, rest)[1] <= gold - price + SURE * self.coming())
                                             for p in robbed)):
                continue
            above |= {key} if robbed else set()
            scored.append(((worth + PINNED * (key in pinned or bool(robbed))) * (1 + saved), price, key, move))
        scored = sorted(scored, key=lambda s: -s[0])[:6]
        def bill(chosen):
            """Total price of the set. A shared component cannot be spent twice: combines come first, the column resells what is missing."""
            total, have = 0, owned
            for _, price, key, move in sorted(chosen, key=lambda s: (s[3][0] != "craft", -s[0])):
                extra = missing_parts(catalog, key, have)[1] - missing_parts(catalog, key, owned)[1]
                if extra > 0 and move[0] != "finish":
                    return gold + 1
                total, have = total + price + 1.03 * extra, after(catalog, key, have)
            return total
        sets = [c for n in range(1, len(scored) + 1) for c in combinations(scored, n)
                if sum(s[1] for s in c) <= gold and bill(c) <= gold]
        if not sets:
            return None
        reach = gold + SURE * self.coming()
        totals = {key: total for key, _, total in shop}
        # an unpinned column is replaced too: worth more than every pinned one, it goes before them if they can wait (17 Dec: the gold
        # saved for Watcher's Gaze went to a pinned Bracer while the Gaze was on the shelf and payable). Not if it is the cheaper one:
        # then the gold would sit idle and the cheap column can be pinned instead
        held = [s for s in scored if s[2] in pinned]
        leaving = [s for s in scored if held and s[3][0] == "finish" and s[2] not in pinned and all(s[0] > h[0] - PINNED and s[1] > h[1] for h in held)]

        def rank(chosen):
            """Do not split the gold for another item while there is a pinned item or an inventory combine. But a pinned column stays
            and a limited time offer does not: if the pinned ones can still be paid for in the next shop, the offer goes first (17 Dec:
            the 5,200 Assault Cuirass was finished and the 980 Shard was missed)."""
            keys = [s[2] for s in chosen]
            safe = bool(pinned) and sum(totals.get(p, 0) for p in pinned if p not in keys) <= reach - bill(chosen)
            fleeting = [s for s in chosen if s[3][0] == "buy" and s[3][1][1] > 1900 and s[2] not in wishes
                        and all(s[0] > h[0] - PINNED for h in held if h not in chosen)]  # not a lesser one (17 Dec: Scepter before the goal)
            first = sum(s[2] in pinned or s[2] in above or s[3][0] == "craft" or safe and (s in fleeting or s in leaving) for s in chosen)
            return not final and first, not final and safe and len(fleeting) + sum(s in leaving for s in chosen), sum(s[0] for s in chosen)
        best = max(sets, key=rank)
        # combine first: a later purchase may eat the components in hand (Buckler: Assault Cuirass / Vladmir's)
        # then the most valuable one: the player may stop halfway
        _, price, key, move = min(best, key=lambda s: (s[3][0] != "craft", s not in leaving, -s[0]))
        # a finished column is replaced at once, a combine can wait: the new column may want the loose parts (17 Dec: Sange used up the
        # Ogre Axe that the next column, Echo Sabre, needed). Only if neither touches the other's parts
        free = [s for s in best if s[3][0] == "finish" and missing_parts(catalog, s[2], after(catalog, key, owned))[1] == missing_parts(
            catalog, s[2], owned)[1] and missing_parts(catalog, key, after(catalog, s[2], owned))[1] == missing_parts(catalog, key, owned)[1]]
        if not final and move[0] == "craft" and free:
            _, price, key, move = max(free, key=lambda s: s[0])
        # both fit: the pinned column would stay, the offer would not; the discounted Shard goes first because the player wants it so
        fleeting = [s for s in best if s[3][0] == "buy" and s[3][1][1] > 1900 and (key in pinned or s[2] == SHARD)]
        if not final and fleeting and move[0] != "craft":
            _, price, key, move = max(fleeting, key=lambda s: s[0])
        self.best, self.cost = [(s[2], s[3]) for s in best], bill(best)
        # the same item by another way: a column whose part carries an augment beats the bare part if the augment is worth the difference
        # (18 Dec: a 450 Belt for Power Treads next to the pinned column, 700 with an augment that costs 500 alone)
        plain = next(g for cost, g, way in ways[key] if way == move)
        cost, more, way = max(ways[key], key=lambda w: w[1] - w[0] if self.cost - price + w[0] <= gold else -10 ** 6)
        if way[0] != "craft" and move[0] != "craft" and more - cost > plain - price:
            self.best, self.cost = [(k, way if k == key else m) for k, m in self.best], self.cost - price + cost
            price, move = cost, way
        return key, price, move

    def delays(self, catalog, key, price, gold, totals, pinned):
        """Does this component delay a more valuable pinned item that would finish in the next shop? (Shard was left 14 gold short.)"""
        reach = gold + self.coming()
        return any(reach - price < totals.get(other, 0) <= reach and self.worth(catalog, other) >= self.worth(catalog, key)
                   for other in pinned if other != key)

    def part(self, catalog, goal, cards, gold, owned, pinned, left):
        """The target's best affordable missing component -> (price, move); the target must be near or pinned, so gold is not scattered."""
        need, rest = missing_parts(catalog, goal, owned, {c["key"] for c in cards})
        best = None
        if self.full(catalog, owned):  # it would lie in the backpack without effect, while the pinned column keeps its price
            return None
        for card in cards:
            if card["key"] not in need or card["price"] > gold or card["line"][1] > 1900 or not self.fits(catalog, goal, card["key"]):
                continue
            share = 1 - (rest - card["base"]) / catalog.items[goal]["cost"]
            if goal not in pinned and left - card["price"] > 1500 and share < .4 and left > gold + self.coming():
                continue  # do not spend gold on a single component for a target that will not finish in the next shop either
            # if the column finishes in the next shop, the surcharge of an augmented component is paid anyway: its augment should work already
            # in this round (17 Dec: Quarterstaff was bought before a Morbid Mask that carried an augment)
            # and so does its penalty in a pinned column (18 Dec: the Gloves of Haste of the pinned Power Treads waited a round for "all stats -2")
            soon = left <= gold + SURE * self.coming()
            extra = 0 if soon else max(0, card["price"] - card["base"])
            value = card["base"] + card["augment"] - extra - (.3 if soon and goal in pinned else 1) * card["penalty"] - .15 * card["price"]
            if value > 0 and (best is None or value > best[0]):
                best = (value, card)
        # the part belongs to a half that is payable as a whole (Sange for Sange and Yasha): one click on its icon instead of card by card
        half = best and next((c for c in self.read["columns"] if c["key"] and c["key"] != goal and c["total"] and c["total"] <= gold
                              and best[1]["line"] in [card["line"] for card in c["cards"]] and c["key"] not in self.skip
                              and any(c["key"] in option for option in catalog.items[goal]["options"])), None)
        title = half and next((t for k, t, _ in matcher.columns(catalog, self.view) if k == half["key"]), None)
        if title:
            return half["total"], ("finish", title, "FINISH → " + catalog.items[half["key"]]["name"])
        return best and (best[1]["price"], ("buy", best[1]["line"], "BUY → " + catalog.items[goal]["name"]))

    def fits(self, catalog, goal, part):
        """Does the part go into the goal's column? Power Treads is made in three ways and its column in the shop is one of them: with a
        Belt of Strength in hand the column still asks for its Band of Elvenskin and nothing can be combined (18 Dec, the player had to
        undo the purchase; in replays 42 such parts, 31 of them never became the item in that shop)."""
        column = next((c for c in (self.read or {}).get("columns", ()) if c["key"] == goal), None)
        if not column or len(catalog.items[goal]["options"]) < 2:
            return True
        left = {card["key"] for card in column["cards"] if not card["owned"]}
        return not left or part in matcher.closure(catalog, left)

    def sealed(self, catalog, parent, key, owned, spare):
        """Does this item complete a held half: the two combine for free, or for a recipe the spare gold pays?"""
        names, rest = missing_parts(catalog, parent, [*owned, key])
        return rest == 0 or rest <= spare and all(catalog.items.get(n, {}).get("recipe") for n in names) \
            and missing_parts(catalog, parent, owned)[1] < catalog.items[parent]["cost"]

    def pin(self, catalog, shop, gold, owned, pinned, left):
        """A column that must not escape and cannot be bought now: first the target, then one whose component is held or valuable."""
        if len(pinned) >= PINS:
            return None
        ranked = []
        # 19 thousand player pins: after act 2, once the remainder exceeds 1.2 times the next income, under half finish in two shops
        income = economy.income(self.round)
        reach = gold + REACH[4 if self.round == 13 else self.stage] * income - self.life * (self.lives == 0)  # the life comes first
        # a pin the next shop cannot pay for anyway does not compete for this gold (17 Dec: the player pinned a 6,300 Apex and the
        # half-bought Yasha, 1,000 short, was left unpinned)
        locked = sum(t for k, _, t in shop if k in pinned and t <= reach)
        for key, title, total in shop:
            if key in self.skip:
                continue
            worth = self.worth(catalog, key, self.act_when(total))
            lacking, edge = missing_parts(catalog, key, owned), self.edge(catalog, key, owned)
            if edge is not None and edge < UPGRADE:
                continue
            have = 1 - lacking[1] / catalog.items[key]["cost"]
            # the other half is held and the two combine for free (Yasha in the bag, Sange on the shelf): it is worth the item it becomes
            # (17 Dec: with Enchanted Quiver just bought, Dragon Lance for Ballista was left unpinned: the recipe counts if the next shop pays both)
            pair = [k for k in self.parents(catalog, key) if k not in owned and key not in owned
                    and self.sealed(catalog, k, key, owned, gold + SURE * income - total - locked) and self.worth(catalog, k, 3) >= .85 * self.worthy]
            if pair and self.lives == 0 and gold >= self.life and key != self.focus and self.round == 13:
                continue  # the life for the finale first; the pin is shown right after it
            for k in pair:
                worth, have = max(worth, self.worth(catalog, k, 3)), max(have, catalog.items[key]["cost"] / catalog.items[k]["cost"])
            far = key == self.focus and not pinned and self.round < 12 and total <= gold + 1.8 * income  # patience for a single target
            if key in pinned or total <= gold or total + locked * (self.stage > 1) > reach and not far:
                continue
            if self.round >= 12 and total + sum(t for k, _, t in shop if k in pinned and self.worth(catalog, k) >= worth - OUTRANK) > self.purse(gold):
                continue  # cannot be paid for together with the pinned ones, unless it is far better than them
            if all(catalog.items.get(p, {}).get("recipe") for p in lacking[0]) and not shopgen.column_only(key):
                continue  # an item with only its recipe left always stays in the "combine" row
            if key != self.focus and have < .3 and (book(self.hero).get(catalog.items[key]["name"], {}).get("pin") or 0) <= -2:
                continue  # on this hero, those who pinned it won less than those who passed (unaffordable pins: keep the target anyway).
                # Not once a component of it was bought (17 Dec: Blade of Alacrity for Specialist's Array, then the column was let go)
            # an item with only its recipe left that cannot enter the "combine" row: if not pinned, it never appears in the next shop
            # (17 Dec: with two Bracers in hand, the 990 Vambrace recipe was missed)
            last_step = all(catalog.items.get(p, {}).get("recipe") for p in lacking[0]) and worth * (1 + have) >= .85 * self.worthy
            # gold is reserved for another target, unless the next shop pays both and they do not need the same part, such as the boots
            # (18 Dec: Power Treads, payable next to the Vambrace that lacked 30 gold, was rerolled away without a pin)
            both = total + left <= gold + income and self.focus in catalog.items and missing_parts(
                catalog, key, after(catalog, self.focus, owned))[1] <= lacking[1]
            if key != self.focus and 0 < left - gold <= NEAR and not last_step and not pair and not both:
                continue
            if catalog.items[key]["cost"] < 1400 and not last_step and self.stage > 1:
                continue  # a Bracer is not worth the place of a new offer
            # beside another pin only a held half counts, or a far better item (17 Dec: Assault Cuirass, 81, next to the player's Apex, 42)
            better = worth >= self.worthy and all(worth >= self.worth(catalog, k) + OUTRANK for k in pinned)
            # it upgrades a finished item in its own slot (Vambrace into Apex): no new slot, and the pin is free. Pinned against not pinned,
            # payable with the next income: +1.7 ±1.8 over 7,642 shops; 71% of players pin it (18 Dec: the Apex column came back two shops later)
            worn = any(p in owned and self.whole(catalog, p) and catalog.items[p]["cost"] >= 1400 for p in catalog.items[key]["parts"])
            if have >= .2 and worth >= self.worthy - (20 if worn else 10) or better or last_step:
                ranked.append((key == self.focus, worth * (1 + have), title, key))
        if ranked:
            *_, title, key = max(ranked)
            return "pin", title, "PIN → " + catalog.items[key]["name"]

    def pin_panel(self, lines, gold):
        """An augment not affordable now but worth more than its price: the panel has its own pin, so it stays for the next shop."""
        offer, head = self.read["augment_offer"], matcher.panel_head(lines)
        if not head or self.panel or not offer or not offer["price"] or not gold < offer["price"] <= gold + self.coming() / 2:
            return None
        if self.bonus(offer) - self.cost_of(offer["penalties"]) < 1.4 * offer["price"]:  # JUDGMENT: clearly better than an ordinary new one
            return None
        return "pin", [head[0], head[1], head[2], head[3] + 45, head[4]], "PIN → " + offer["ability"]

    def open_panel(self, lines, gold):
        """A pinned augment that does not deserve its price (in the final shop: cannot be bought) blocks the spot of a new offer."""
        offer, head = self.read["augment_offer"], matcher.panel_head(lines)
        if not (self.panel and head and offer and offer["price"]):
            return None
        value = self.bonus(offer) - self.cost_of(offer["penalties"])
        if value >= .8 * offer["price"] and not (self.round == economy.LAST and offer["price"] > gold):
            return None
        move = "pin", [head[0], head[1], head[2], head[3] + 45, head[4]], "UNPIN → " + offer["ability"]
        return None if self.ignored(move) else move

    def completes(self, gift):
        """Is free gold exactly what a pinned item lacks? (17 Dec: with Bashy's 250 gold the 3,200 Desolator, 153 short, would have been
        finished before the boss.) Returns the bonus as a score difference."""
        return 10 if any((self.gold or 0) < total <= (self.gold or 0) + gift for total in self.due.values()) else 0

    def robs(self, price):
        """Does a paid choice eat the gold that would finish a pinned item in the shop opening right after? (17 Dec: the 1,000 gold
        given to Doozy left Satanic 339 gold short, and the Claymore bought for it sat idle.) Returns the penalty as a score difference."""
        gold, extras = self.gold or 0, (0,)
        if self.round == economy.LAST:  # two lives are bought first: an item that does not fit beside them cannot be robbed
            # (17 Dec: 3,023 gold, no lives, the Apex 3,000 short: "LEAVE" was shown although the 1,000 amplifier fitted after the lives)
            extras = (0, 2 * self.life) if self.counted is None else (max(0, 2 - self.counted) * self.life,)
        return 10 if price and any(gold - price < total + extra <= gold for total in self.due.values() for extra in extras) else 0

    def paid_here(self, lines):
        """An NPC takes one pick: once the gold has dropped by the price of a card on this screen, the screen is used and closing, and
        nothing is marked or asked (18 Dec: in all five Doozy visits the closing screen kept a PICK; at 02:01:08 it moved to the 2,000
        card the player could no longer buy). A visit unseen for VISIT seconds starts over: the shop in between may have spent gold."""
        who, now = npc.who(lines), time.monotonic()
        self.used = False
        if not who or self.gold is None:
            return False
        # the same NPC unseen for VISIT seconds is a new visit; the round title can flip during one (18 Dec: 12 -> 13 on the Doozy screen)
        if not self.visit or self.visit[1] != who or now - self.visit[3] > VISIT:
            self.visit = self.round, who, self.gold, now, self.gold
        # measured from the highest gold of the visit: income can arrive while the screen is open (18 Dec, Hoodwink Doozy: 4,908 on
        # arrival, 5,238 a second later, 4,238 after the 1,000 Amplifier: the drop from the arrival looked like 670)
        self.visit = self.round, who, max(self.visit[2], self.gold), now, min(self.visit[4], self.gold)
        spent, got = self.visit[2] - self.gold, self.gold - self.visit[4]
        cards = npc.offers(self.hero, lines, 10 ** 6)
        prices = {npc.cost(lines, line, who, name) for _, line, name in cards}
        prices |= {price for (name, _), price in npc.PAID.items() if name == who}  # a card title cut short by OCR
        # a gold card taken counts too (18 Dec, Windranger: Splashy's "Take the Gold", 613 -> 863, stayed marked)
        gifts = {npc.gift(lines, line) for _, line, _ in cards}
        self.used = spent > 0 and any(price and abs(spent - price) <= 5 for price in prices) or \
            got > 0 and any(gift and abs(got - gift) <= 5 for gift in gifts)
        return self.used

    def choose(self, lines):
        """Choice screen: NPC offer or souvenir. Scores are win-rate differences."""
        def plain(text):  # OCR swallows spaces: "GUMMYViTAMiN"
            return matcher.fold(re.sub(r"\W", "", matcher.norm(text)))
        values = {plain(k): v + npc.SOUVENIRS.get(k, 0) for k, v in table(self.hero).get("souvenirs", {}).items()}
        for i, name in enumerate((brain.load_builds(self.hero) or {}).get("souvenirs", [])):
            values.setdefault(plain(name), 60 - 3 * i)
        offers = [o for o in npc.offers(self.hero, lines, self.gold, self.deals) if o[0] is not None]
        # only Crumpy or the reward screen gives a souvenir; a name seen at another NPC is an augment in an open tooltip
        # when OCR confuses a single letter ("GLEAMiNeHAMMER") the card is not recognized and no choice suggestion appeared
        known = [(matcher.closest(tuple(values), text, .86), o) for o in lines if npc.titled(o) and (len(text := plain(o[0])) > 5 or text in values)]
        relics = [] if npc.who(lines) not in (None, "Crumpy") else [(values[name], o) for name, o in known if name]
        names = {plain(k): k for k in table(self.hero).get("souvenirs", {})}
        self.gifts = [(names[name], o) for name, o in known if name in names] if relics else []
        if self.paid_here(lines):
            return None
        if offers:
            if relics:
                held = [values.get(plain(name), 60) for name in self.keepsakes] or [60]  # 60: unread, a typical first souvenir
                top = max(score for score, _ in relics)
                over = npc.keepsake_augment(sum(held) / len(held), top, self.round > 6) + (top - 50) / 15
                offers = [(over if "Souvenir Augment" in name else score, line, name) for score, line, name in offers]
            offers += [((score - 50) / 15, line, "") for score, line in relics]
            offers = [(score - self.robs(npc.cost(lines, line, npc.who(lines), name)) + self.completes(npc.gift(lines, line)), line, name) for score, line, name in offers]
            # when an opened tooltip covered the best card, the marker moved to the second card: a card seen at the same NPC stays valid
            best = max(offers, key=lambda o: o[0])
            mark = self.round, npc.who(lines), tuple(sorted(self.deals.items()))  # a different item to give voids the old decision
            if mark == self.choice[0] and self.choice[1][0] > best[0]:
                best = self.choice[1]
            self.choice = mark, best
            score, line, _ = best
            if score <= npc.LEAVE:  # if there is no "Leave" (Bashy) the choice is mandatory: the less bad one
                line = npc.leave(lines) or len(offers) > 1 and line
            self.told = line and ("choice", line, "PICK")
            return self.told
        if self.gold is not None and not relics and npc.leave(lines) and npc.offers(self.hero, lines, 10 ** 6) \
                and not npc.offers(self.hero, lines, self.gold):  # no card is affordable
            return "choice", npc.leave(lines), "PICK"
        if not relics and self.choice[0] and npc.who(lines) == self.choice[0][1] and self.round == self.choice[0][0] and self.told:
            return self.told  # a tooltip covers every card (17 Dec: an inventory item opened over Recycleseus): the advice stays
        if not relics or len(relics) == 1 and relics[0][0] < 50:
            return None  # the others are unknown: ask Sonnet
        return "choice", max(relics, key=lambda s: s[0])[1], "PICK"
