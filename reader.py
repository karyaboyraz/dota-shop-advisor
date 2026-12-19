"""Turns the OCR lines of one shop screen into a clean, self-checking state.

The game's price formula matched the recordings to the exact integer:
    price = round((base + augment cost) * (100 + inflation - 20 * discount) / 100)
So each card has only a few possible prices. The OCR number must snap to one of them,
and the cards in a column plus the recipe must add up to TOTAL. A number that does not fit is not written (None).
Coordinates are for 2560x1440. The "line" fields are the given OCR lines themselves.
The x of the text is fixed: text that is not aligned belongs to the tooltip opened by the mouse and is not written to a card; a lone
base price on a card the tooltip touches may be an "old price" and stays None if TOTAL does not confirm it.

Extra fields: "repaired" means the number came from the formula/total, not from the screen; in a column "hidden"
means covered or scrolled-away components; "inflation" is the inflation percent. In a penalty, stat None: the penalty
strip is there but its text was not read; amount None: its number was not read.
"""
import re
import struct
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import product

import economy
from gamedata import DATA, hero_slug
from matcher import COLUMN_CENTERS, likely_keys, norm

REROLL_BASE = (50, 125, 200)         # per act; later rerolls add 15n + 5n²; the screen shows 5% less
RARITIES = ("common", "uncommon", "rare", "legendary")
COSTS = (250, 500, 800, 1200)        # m_vecDefaultAffixGoldCosts
MIN_INFLATION = -20                  # Asmodeal's discount (Hexed Bargain, -10%)
MAX_INFLATION = 40                   # sum of "Shop Item Cost", percent
# Eldritch penalty = unit * (rarity index + 1); dark_carnival_game_mode_modifiers.vdata
PENALTIES = {"movement speed": -4, "damage": -5, "spell amplification": -1, "attack speed": -5,
             "health": -30, "mana": -30, "shop item cost": 1, "strength": -3, "agility": -3,
             "intelligence": -3, "all stats": -2}
# Augments with no value in the catalog (not tied to a hero); npc_items_affixes.txt
ITEM_AUGMENTS = {"Item Base Stats": ("stat and passive bonuses", (25, 50, 75, 100)),
                 "Item Active Ability": ("active ability bonuses", (30, 55, 80, 105)),
                 "Item Extra Charge": ("extra charges", (0, 0, 0, 1)),
                 "Adjacent Amplifier": ("adjacent augment power", (25, 50, 75, 100)),
                 "Augment Amplifier": ("augment power", (0, 15, 25, 35))}
# With the game language Turkish, stat texts come translated; written without accents because OCR loses them.
TURKISH = (("temel hasar", "base damage"), ("hasar", "damage"), ("yaricap", "radius"), ("menzil", "range"),
           ("sersemletme", "stun"), ("sure", "duration"), ("sans", "chance"), ("iyilestirme", "heal"),
           ("yanma", "burn"), ("bekleme", "cooldown"), ("inis", "land"), ("can", "health"), ("hiz", "speed"))
NUMBER = r"\d{1,2}\s?[.,]\s?\d{3}(?!\d)|\d{2,5}"


@lru_cache(maxsize=20000)
def flat(text):
    """Plain text for comparison: no spaces, and letters OCR confuses collapsed to one letter."""
    return re.sub("[tl1]", "i", norm(text)).replace(" ", "").replace("0", "o")


@lru_cache(maxsize=20000)
def similar(a, b):
    return SequenceMatcher(None, a, b).ratio()


def numbers(text):
    text = re.sub(r"(?<![A-Za-z])e?[Il]\s?[.,]\s?(?=\d{3}(?!\d))", "1.", text)  # "v I. 162" = 1,162
    text = re.sub(r"(?<=\d)\s(?=\d{1,2}(?![\d.,]))", "", text)                  # "95 0" = 950
    text = re.sub(r"(?<!\d)\d{1,2}\s?[.,]\s?\d{1,2}(?!\d)", "", text)           # "1.70": right side covered, it is 1,700, not 70
    return [int(re.sub(r"\D", "", n)) for n in re.findall(NUMBER, text)]


def read_price(text):
    """"450 A 700 e" -> (700, "up"); if there is an arrow only what follows it is read; if that is empty there is no number."""
    arrows = list(re.finditer(r"(?<![A-Za-z])([AVvY])(?![A-Za-z])", text))
    if not arrows:
        found = numbers(text)
        return (found[-1] if found else None), None
    found = numbers(text[arrows[-1].end():])
    return (found[0] if found else None), "up" if arrows[-1][1] == "A" else "down"


# Account upgrades vary per player and stay constant through a match (9,852 players): the discount percent of discounted cards
# and limited time offers, and of the augment panel. While only 20% and 0% were known, limited time offers and the panel
# had no prices for 65% of players.
SALES, PANEL_CUTS = (20, 21, 22, 25), (0, 1, 3, 5)
ACCOUNT = {"sale": 20, "panel": 0}  # last seen on screen


def single(x):
    """The nearest 32-bit float."""
    return struct.unpack("f", struct.pack("f", x))[0]


@lru_cache(None)
def rounded(base, percent):
    """The game multiplies 32-bit floats, then rounds half up: at 105% 450 becomes 472.49997 -> 472, but 250 becomes 262.5 -> 263
    (17 Dec: expecting 473, the reader dropped whole columns and a payable Sange stayed unseen)."""
    return int(single(base * single(percent / 100)) + .5)


def cost_of(base, extra, inflation, discount):
    return rounded(base + extra, 100 + inflation - ACCOUNT["sale"] * discount)


def learn_sale(lines):
    """From "-22% OFF" labels."""
    seen = Counter(int(hit[1]) for o in lines if (hit := re.search(r"(2[0-5])\s?%\s?O", o[0])) and int(hit[1]) in SALES)
    if seen:
        ACCOUNT["sale"] = seen.most_common(1)[0][0]


def infer_sale(offers, inflation):
    """When the "% OFF" label was unreadable, uses the offer prices: if none fits the known rate and
    all fit one single other rate, that is the rate."""
    known = [(o["base"], o["read"]) for o in offers if o["base"] and o["read"]]
    if len(known) < 2 or any(cost_of(base, 0, inflation, 1) == read for base, read in known):
        return False
    fits = [s for s in SALES if all(rounded(base, 100 + inflation - s) == read for base, read in known)]
    if len(fits) == 1:
        ACCOUNT["sale"] = fits[0]
    return len(fits) == 1


def digits_lost(read, real):
    """Is the number a garbled OCR version of the real one: leading digit dropped, old price stuck on, one digit different."""
    a, b = str(read), str(real)
    if len(a) >= 2 and len(a) < len(b) and b.endswith(a) or len(b) >= 3 and len(a) > len(b) and a.endswith(b):
        return 1
    if len(a) == len(b) >= 3 and sum(x != y for x, y in zip(a, b)) == 1:
        return 2
    return None


# --- game data ---------------------------------------------------------------------------------

@lru_cache(maxsize=2)
def names_of(catalog):
    """{flat name: [key]}"""
    found = {}
    for key, item in catalog.items.items():
        if not item["recipe"]:
            found.setdefault(flat(item["name"]), []).append(key)
    return found


@lru_cache(maxsize=2)
def offers_of(catalog):
    """What can appear in a limited time offer: {flat name: (key, name, base price, kind)}"""
    found = {name: (keys[0], catalog.items[keys[0]]["name"], catalog.items[keys[0]]["cost"], "item")
             for name, keys in names_of(catalog).items()}
    text = (DATA / "dark_carnival_game_mode.vdata").read_text(encoding="utf-8-sig")
    block = text[text.index("m_LimitedTimeOfferItems"):text.index("m_mapLimitedTimeSlotTypeToWeight")]
    for key in re.findall(r'"(item_\w+)"', block):  # among same-named items (Dagon 1-5), the one in the offer
        if key in catalog.items:
            item = catalog.items[key]
            found[flat(item["name"])] = (key, item["name"], item["cost"], "item")
    kinds = {"item_dark_carnival_socket_tool_upgrade": "upgrader", "item_dark_carnival_socket_tool_cleanse": "cleanser"}
    for file in ("npc_items_relics.txt", "npc_items_custom.txt"):
        text = (DATA / file).read_text(encoding="utf-8-sig", errors="replace")
        for block in re.split(r"^\t(?=\"item_)", text, flags=re.M)[1:]:
            key, cost = block[1:block.index('"', 1)], re.search(r'"ItemCost"\s+"(\d+)"', block)
            name = catalog.abilities.get(key)
            if cost and name and (key in kinds or "_relic_" in key):
                found[flat(name)] = (key, name, int(cost[1]), kinds.get(key, "souvenir"))
    shard = catalog.items["item_aghanims_shard"]
    found[flat(shard["name"])] = (shard["key"], shard["name"], shard["cost"], "shard")
    return found


@lru_cache(maxsize=8)
def augments_of(catalog, slug):
    """{flat ability name: (name, lists of [(label, four values), ...])}: the hero's own + souvenirs."""
    found = {flat(name): (name, [[row]]) for name, row in ITEM_AUGMENTS.items()}
    for augment in catalog.augments:
        own = augment["ability"].startswith(slug + "_")
        if not augment["name"] or not (own or "_relic_" in augment["ability"]):
            continue
        rows, labels = [], list(augment["labels"])
        for key, value in augment["values"].items():
            try:
                steps = tuple(float(v) for v in str(value).split())
            except ValueError:
                continue
            label = {"AbilityCooldown": "cooldown", "AbilityManaCost": "mana cost",
                     "additional_levels": "levels"}.get(key) or (labels.pop(0) if labels else key.replace("_", " "))
            if len(steps) == 4:
                rows.append((label, steps))
        if rows:
            found.setdefault(flat(augment["name"]), (augment["name"], []))[1].append(rows)
    return found


# --- augment and penalty inside a card ------------------------------------------------------------------

def rarity_of(text):
    """Rarity strip: 0-3, -1 for eldritch, otherwise None."""
    word = flat(text)
    if word in ("siradan", "common"):
        return 0
    if re.fullmatch(r"sira(d[is]{2,3}|disi|d[is]*)?", word) or word == "uncommon":
        return 1
    if word in ("nadir", "rare"):
        return 2
    if similar(word, "efsanevi") >= .8 or word == flat("legendary"):
        return 3
    if re.fullmatch(r"do[cg]a[ou]?s[itu]*", word) or word == flat("eldritch"):
        return -1
    return None


def signed(text):
    found = re.findall(r"([+\-—–])\s?(\d+(?:[.,]\d+)?)", text)
    if not found:
        return None
    value = float(found[-1][1].replace(",", "."))
    value = int(value) if value == int(value) else value
    return value if found[-1][0] == "+" else -value


def penalty_of(text):
    """"ATTACK SPEED: -15" -> ("attack speed", -15); None if the number was not read."""
    label = re.split(r"[:+\-—–\d]", text)[0]
    if len(label) < 4:
        return None
    word = flat(label)
    if word == flat("ability"):  # the tooltip's "ABILITY: Passive" resembles "agility" at .857
        return None
    best = max(PENALTIES, key=lambda name: similar(flat(name), word))
    if similar(flat(best), word) < .85:
        ends = [n for n in PENALTIES if len(word) >= 5 and flat(n).endswith(word)]  # its left is under the tooltip
        if len(ends) != 1:
            return None
        best = ends[0]
    return best, signed(text)


def penalty_start(text):
    """First word left over from a penalty strip: "ALL" -> ("all stats", None); (None, None) if not recognised."""
    word = norm(re.split(r"[:+\-—–\d]", text)[0])
    hits = [n for n in PENALTIES if len(word) >= 3 and n.startswith(word)]  # flat() confuses "all" with "att"
    return (hits[0] if len(hits) == 1 else None), signed(text)


def checked_penalty(stat, amount, rarity):
    """A penalty is always unit * 1..4; if the augment's rarity is known, the exact value is known too."""
    if stat is None:
        return None
    allowed = [PENALTIES[stat] * n for n in (1, 2, 3, 4)]
    if rarity is not None:
        allowed = [allowed[rarity]]
        amount = allowed[0] if amount is None else amount
    return amount if amount in allowed else None


def read_augment(found, texts, rarity):
    """Ability + stat texts -> augment in the catalog; if the number was not read it is completed from the rarity."""
    ability, variants = found
    english = " ".join(norm(t.translate(str.maketrans("ıİşŞçÇğĞüÜöÖåÅâÂéÉ", "iIsScCgGuUoOaAaAeE"))) for t in texts)
    for turkish, word in TURKISH:
        english = english.replace(turkish, word)
    english = flat(english)
    amounts = [abs(n) for n in (signed(t) for t in texts) if n is not None]
    heads = {flat(re.split(r"[:+\-—–\d]", t)[0]) for t in texts}
    levels = range(4) if rarity is None else [rarity]

    def score(rows):
        label = sum(2.5 if flat(row[0]) in heads else 2 if flat(row[0]) in english else
                    sum(flat(w) in english for w in row[0].split()) / len(row[0].split()) for row in rows)
        hits = max(sum(a in [row[1][n] for row in rows] for a in amounts) for n in levels)
        return (label + 1.5 * hits) / len(rows) ** .5

    ranked = sorted(variants, key=score, reverse=True)
    stat = amount = None
    if ranked and score(ranked[0]) >= .5 and (len(ranked) == 1 or score(ranked[0]) > score(ranked[1])):
        stat, steps = ranked[0][0]
        if rarity is None:
            fits = [n for n in range(4) if amounts and amounts[0] == steps[n]]
            rarity = fits[0] if len(fits) == 1 else None
        if rarity is not None and (not amounts or any(row[1][rarity] in amounts for row in ranked[0])):
            amount = steps[rarity]
            amount = int(amount) if amount == int(amount) else amount
            if stat in ("cooldown", "mana cost"):
                amount = -amount
    if stat is None and texts:
        stat = norm(re.split(r"[:+\-—–\d]", texts[0])[0]) or None
        amount = next((n for n in map(signed, texts) if n is not None), None)
    return {"ability": ability, "stat": stat, "amount": amount,
            "rarity": RARITIES[rarity] if rarity is not None else None}


def centered(line, middle, room=25):
    return abs(line[1] + line[3] / 2 - middle) < room


def read_block(catalog, slug, lines, left, middle, name_end=9999):
    """Card body -> (ability record, stat texts, rarity, penalties, eldritch?, strip y).

    left: x where the text starts; a full line starting elsewhere belongs to the tooltip covering the card.
    name_end: largest y where the ability name can be."""
    abilities = augments_of(catalog, slug)
    ability, texts, penalties, rarity, eldritch, strip = None, [], [], None, False, None
    kind = next((level for o in sorted(lines, key=lambda o: o[2]) if (level := rarity_of(o[0])) is not None and centered(o, middle)), None)
    for line in sorted(lines, key=lambda o: o[2]):
        level = rarity_of(line[0])
        if level is not None:
            if not centered(line, middle) or strip is not None:
                continue
            strip = line[2]
            if level < 0:
                eldritch = True
            else:
                rarity = level
            continue
        word, cut = flat(line[0]), abs(line[1] - left) > 20
        if ability is None and strip is None and line[2] < name_end and (len(word) >= 4 or word in abilities):
            hit = word if word in abilities else max(abilities, key=lambda n: similar(n, word))
            tail = [n for n in abilities if len(word) >= 5 and n != word and (n.endswith(word) if cut else n.startswith(word))]
            # "BATTLE TUNCE" is equally far from Trance and Stance: whichever has its label on the card wins
            near = [n for n in abilities if similar(n, word) >= similar(hit, word) - .05] if word not in abilities and similar(hit, word) >= .8 else ()
            if len(near) > 1:
                body = flat(" ".join(o[0] for o in lines))
                hit = max(near, key=lambda n: (max(len(flat(row[0])) * (flat(row[0]) in body) for rows in abilities[n][1] for row in rows), similar(n, word)))
            if not cut and similar(hit, word) >= .8 or len(tail) == 1:
                ability = abilities[hit if similar(hit, word) >= .8 else tail[0]]
                continue
        if not re.search(r"[A-Za-z]{3}", line[0]):
            if texts and strip is None and not cut:
                texts.append(line[0])  # the stat's number that dropped to the next line: "+60"
            continue
        penalty = penalty_of(line[0])
        if cut and not (penalty and flat(penalty[0]) not in word):  # a penalty text with its left covered stays
            continue
        if penalties:
            continue  # a card has only one penalty
        if not penalty and strip is not None and not eldritch and 20 < line[2] - strip < 48:
            penalty = penalty_start(line[0])  # only the penalty is written under the strip
        # if there is a rarity strip, the text above it is the augment's own stat even if the ability name was not read
        if penalty and (strip is not None or ability is None and kind in (None, -1) or (penalty[1] or 0) < 0 or penalty[0] == "shop item cost"):
            penalties.append(penalty)
        elif strip is None:
            texts.append(line[0])
    if eldritch and not penalties and texts and ability is None:
        penalties, texts = [penalty_start(texts[0])], []
    return ability, texts, rarity, penalties, eldritch, strip


# --- columns --------------------------------------------------------------------------------------------

def fit(text, name):
    """Is the OCR text a garbled version of this item name: .9 if truncated, otherwise similarity."""
    word, name = flat(text), flat(name)
    if len(word) >= 5 and (name.endswith(word) or name.startswith(word)):
        return .9
    return similar(word, name) if len(word) >= 4 else 0


def capital(text):
    """Names in the shop are in capitals; "Aghanim's Shard" is a subheading of the tooltip."""
    letters = [c for c in text if c.isalpha()]
    return sum(c.isupper() for c in letters) * 2 >= len(letters)


def card_lines(column, center, names, exact=False):
    """Lines that can be card titles: [(line, {name: fit})]; 1 = full name present.

    Card names always start 68 pixels left of the column center; a full name elsewhere belongs to the tooltip."""
    found = []
    for line in column:
        left = line[1] - center
        if not 383 < line[2] < 1125 or not re.search(r"[A-Za-z]{3}", line[0]) or re.search(r"[:+]", line[0]) or not capital(line[0]):
            continue
        scores = {n: 1 for n in names if len(flat(n)) >= 4 and flat(n) in flat(line[0]) and -160 < left < -50}
        if not scores and not exact and -100 < left < 60:
            scores = {n: s for n in names if (s := fit(line[0], n)) >= .72 and (left < -50 or flat(n) != flat(line[0]))}
        if scores:
            found.append((line, scores))
    return found


def match_option(catalog, option, column, center):
    """Distributes the recipe's components to the on-screen titles -> [(component, line or None)]."""
    parts = [p for p in option if p in catalog.items and not catalog.items[p]["recipe"]]
    left, placed = Counter(parts), []
    lines = card_lines(column, center, {catalog.items[p]["name"] for p in parts})
    for line, scores in sorted(lines, key=lambda f: -max(f[1].values())):
        fits = sorted((-scores[catalog.items[p]["name"]], p) for p in left
                      if left[p] and catalog.items[p]["name"] in scores)
        if len(fits) > 1 and fits[0][0] == fits[1][0]:
            continue  # "BOOSTER": unclear which component
        if fits and not any(abs(line[2] - o[2]) < 40 for _, o in placed):
            left[fits[0][1]] -= 1
            placed.append((fits[0][1], line))
    return placed + [(p, None) for p, n in left.items() for _ in range(n)]


def foreign_lines(lines):
    """Lines that do not fit the column layout: the tooltip opened over cards, or the fading act summary."""
    found = []
    for line in lines:
        if not (200 < line[2] < 1060 and COLUMN_CENTERS[0] - 216 < line[1] < 1900 and re.search(r"[A-Za-z]{3}", line[0])):
            continue
        if any(0 <= line[1] - o[1] - o[3] < 15 and abs(line[2] - o[2]) < 6 for o in lines):
            continue  # continuation of a name split in two: "MITHRIL" + "HAMMER"
        center = min(COLUMN_CENTERS, key=lambda c: abs(line[1] + line[3] / 2 - c))
        left = line[1] - center
        if not (-90 < left < -50 and capital(line[0]) or -175 < left < -130 or centered(line, center, 30)
                or 325 < line[2] < 355 or re.search(r"OF", line[0]) or similar(flat(line[0]), "owned") >= .8):
            found.append(line)
    return found


class Card:
    """A card on screen: what was read and its possible prices."""

    def __init__(self, catalog, slug, key, line, bottom, column, center, owned, floor, foreign=()):
        self.key, self.line, self.base = key, line, catalog.items[key]["cost"]
        self.owned, self.read, self.arrow, self.off = key in owned, None, None, False
        self.ability, self.texts, self.rarity, self.penalties = None, [], None, []
        self.eldritch, self.strip, self.owned_text = False, None, False
        self.floor, self.bottom = floor, min(bottom, floor)  # visible bottom of the column, top of the next card
        self.unseen = line is None or line[2] > floor - 110  # body not visible: no way to know if the card has an augment
        self.bare = self.covered = self.below = self.cut = self.plain = False
        if line is None:
            return
        y = line[2]
        self.bare = bottom < floor and bottom - y < 130  # next card right below: an augment or penalty card is at least 215 pixels
        strip = sorted((o for o in column if 14 <= o[2] - y <= 40 and -160 < o[1] - center < 10
                        and not re.search(r"[A-Za-z]{3}|^\W*\+", o[0])), key=lambda o: o[1])
        self.read, self.arrow = read_price(" ".join(o[0] for o in strip))
        self.owned_text = any(14 <= o[2] - y <= 40 and similar(flat(o[0]), "owned") >= .8 for o in column)
        self.off = any(10 < y - o[2] < 34 and o[1] - center > 60 and re.search(r"OF", o[0]) for o in column)
        body = [o for o in column if y + 40 < o[2] < bottom - 8 and -185 < o[1] - center < 60
                and (o[1] - center < -50 or rarity_of(o[0]) is not None)]
        # The card's own text is 62-130 pixels below, its strip 150-197 (235-240 for an augment with two
        # abilities: Troll, Kez, Bex). If neither exists, the texts read below belong to the next card, whose title was not read.
        near = any(o[2] - y < 130 and abs(o[1] - center + 152) < 20 for o in body)
        strip_y = min((o[2] for o in body if 140 < o[2] - y < (246 if near else 205) and rarity_of(o[0]) is not None
                       and centered(o, center)), default=None)
        end = strip_y + 45 if strip_y else y + 245 if near else 0
        (self.ability, self.texts, self.rarity, self.penalties, self.eldritch, self.strip) = read_block(
            catalog, slug, [o for o in body if o[2] < end and (o[2] - y > 140 or rarity_of(o[0]) is None)], center - 152, center, y + 90)
        # A tooltip is at least 460 pixels wide, its text starts at its left edge. If it is over the card, the augment, penalty
        # and new price may be hidden. below: the box is not on the card itself but in the space under it.
        over = [o[2] - y for o in foreign if o is not line and o[1] - 20 < center + 170 and o[1] + max(o[3], 460) > center - 150]
        self.covered = not self.bare and any(-40 < d < min(self.bottom - y, 200) for d in over)
        self.below = not self.bare and any(0 < d < self.bottom - y for d in over)
        # Either the next card is adjacent or only a penalty sits where the augment would be:
        # the price difference cannot come from an augment.
        self.plain = self.bare or not self.ability and self.rarity is None and not self.texts and (
            self.eldritch or bool(self.penalties))
        self.cut = self.covered and line[1] - center > -50  # left of the name is covered: the price's leading digit may be too
        if self.covered and self.read is not None and self.read < 100:
            self.read = None  # "400" may have been cut to "40"
        if self.covered and any(flat(o[0]) in ("sira", "sirad") for o in body):
            self.rarity = None  # "SIRA DIŞI" (uncommon), or "SIRADAN" (common) with its right side covered

    def choices(self, inflation):
        """[(doubt score, price, rarity, discount)]; price 0 = already owned."""
        blind = self.read is None  # if the price was not read the only evidence is the strip and label, so they weigh more
        # An uncovered card whose name was read but price was not is often a faintly drawn OWNED; inventory info can arrive late.
        none = 0 if self.owned_text else (1.5 if self.line is None else .5) if self.owned else 2.5 if self.bare else 4
        found = [(none if blind else 7, 0, None, False)]
        plain = cost_of(self.base, 0, inflation, False)
        # No evidence from the body: "no augment text visible" does not mean no augment, it may be covered.
        weak = not self.plain and not self.ability and (self.covered or blind and (self.unseen or self.rarity is None))
        for rarity, extra in [(None, 0), *enumerate(COSTS)]:
            for discount in (False, True):
                price = cost_of(self.base, extra, inflation, discount)
                if blind:
                    doubt = 1 if not self.owned else 3
                elif self.read == price:
                    doubt = 0
                elif self.read == plain and not self.arrow:
                    doubt = .4 if self.covered else 2.5  # only the old price may remain on screen, right side covered
                else:
                    doubt = digits_lost(self.read, price) or 7
                    doubt = .4 if doubt == 1 and self.cut else doubt
                doubt += 4 * (self.plain and rarity is not None)
                if weak:
                    doubt += .5 * (rarity != self.rarity)
                elif self.rarity is not None:
                    doubt += (1 if self.covered else 3.5 if blind else 2) * (rarity != self.rarity)
                elif self.ability:
                    doubt += 2 * (rarity is None)
                else:
                    doubt += (3.5 if blind else 1.5) * (rarity is not None)
                doubt += (1.5 if blind and not weak else .5) * (discount and not self.off) + 1.5 * (self.off and not discount)
                doubt += (self.arrow is not None) * 1.5 * (price == plain or (price > plain) != (self.arrow == "up"))
                found.append((doubt, price, rarity, discount))
        return sorted(found, key=lambda c: c[0])

    def alone(self, inflation):
        """The choice trusted without help from the total; None for a price not read on screen."""
        first, *rest = self.choices(inflation)
        rival = next(c for c in rest if c[1] != first[1])
        if first[0] > 2 or rival[0] - first[0] < 1 or self.read is None and first[1]:
            return None
        return first


def column_total(column, center):
    """(is there a TOTAL text, number)"""
    row = sorted((o for o in column if 325 < o[2] < 355 and -130 < o[1] - center < 110
                  and ("tal" in o[0].lower() or "lal" in o[0].lower() or not re.search(r"[A-Za-z]{3}", o[0]))), key=lambda o: o[1])
    text = " ".join(o[0] for o in row).replace("±", "")
    hit = re.search(r"[tl]al", text.lower())
    if not hit:
        return False, None
    found = numbers(text[hit.end():])
    return True, found[0] if found else None


def recipe_reading(column, center, after, craft_y):
    """Lone centered price in the recipe box -> (number, y)."""
    for line in sorted(column, key=lambda o: o[2]):
        if (line[2] > after + 60 and abs(line[1] - center) < 32 and abs(line[2] - craft_y) > 14
                and re.fullmatch(rf"\W*(?:{NUMBER})\D{{0,4}}", line[0])):
            return numbers(line[0])[0], line[2]
    return None, None


def title_candidates(catalog, hero, text, middle=True):
    """Title text -> [(key, doubt)]; a full name is the only candidate. middle: the text is at the column center.
    Text not at the center is either a half-covered title or the tooltip's; a whole name is not accepted."""
    names, likely, word = names_of(catalog), likely_keys(catalog, hero), flat(text)

    def pick(keys):  # among same-named items, the one in the hero's pool
        return [k for k in keys if k in likely] or keys

    exact = [n for n in names if len(n) >= 4 and n in word and len(n) >= .7 * len(word)]
    if exact and middle:
        return [(k, 0) for k in pick(names[max(exact, key=len)])]
    found = []
    for name, keys in names.items():
        if not middle and len(name) < len(word) + 2:
            continue
        for key in pick(keys):
            part = len(word) >= 4 and (name.startswith(word) or name.endswith(word) or word in name)
            ratio = .9 if part else similar(name, word) if key in likely else 0
            if ratio >= .6:
                found.append((key, round(3 * (1 - ratio), 2) + .5 * (key not in likely)))
    return sorted(found, key=lambda f: f[1])[:6]


def parse_columns(catalog, hero, lines, owned):
    """Possible builds for each column; which is right is decided once the inflation percent is found."""
    slug, foreign = hero_slug(hero), foreign_lines(lines)
    craft_y = next((o[2] for o in lines if "craftable" in o[0].lower()), -99)
    floor = 1035 if craft_y > 0 else 1135
    likely = likely_keys(catalog, hero)
    pool = {catalog.items[k]["name"] for k in likely if not catalog.items[k]["recipe"]}
    result = []
    for center in COLUMN_CENTERS:
        column = [o for o in lines if abs(o[1] + o[3] / 2 - center) < 210 and 130 < o[2] < 1135]
        has_total, total = column_total(column, center)
        titles = [o for o in column if 150 < o[2] < 180 and capital(o[0]) and abs(o[1] + o[3] / 2 - center) < 110
                  and len(flat(o[0])) >= 3 and not re.match(r"\W*\d", o[0])]
        keys = {}
        for line in titles:
            for key, doubt in title_candidates(catalog, hero, line[0], centered(line, center)):
                if doubt < keys.get(key, (9,))[0]:
                    keys[key] = (doubt, line)
        strong = [line for line, _ in card_lines(column, center, pool, exact=True)]
        priced = any(numbers(o[0]) and 14 <= o[2] - s[2] <= 40 for s in strong for o in column)
        if not has_total and not priced and not any(doubt == 0 for doubt, _ in keys.values()):
            result.append(None)
            continue
        if not any(doubt == 0 for doubt, _ in keys.values()):  # title covered: items whose components match
            seen = [max((n for n in names_of(catalog) if n in flat(o[0])), key=len, default="") for o in strong]
            for key in sorted(likely):
                for option in catalog.items[key]["options"]:
                    parts = {flat(catalog.items[p]["name"]) for p in option if p in catalog.items}
                    if seen and len(set(seen) & parts) == len(set(seen)):
                        keys.setdefault(key, (2.5, None))
        builds = []
        for key, (doubt, line) in keys.items():
            for option in catalog.items[key]["options"]:
                option = option or [key]  # an item with no components: its only card is the item itself
                placed = match_option(catalog, option, column, center)
                tops = sorted(o[2] for _, o in placed if o) or [380]
                recipes = [p for p in option if p in catalog.items and catalog.items[p]["recipe"]]
                read, y = recipe_reading(column, center, tops[-1], craft_y) if recipes else (None, None)
                # If an item needs two Mithril Hammers and only one is held, which one is OWNED is unknown.
                mine = [p for p in owned if option.count(p) <= Counter(owned)[p]]
                mine = option if key in owned else mine  # the item was just completed, the cards are still on screen
                cards = [Card(catalog, slug, p, o, min([t for t in tops if o and t > o[2]] + [y or floor]),
                              column, center, mine, floor, foreign) for p, o in placed]
                cards.sort(key=lambda c: c.line[2] if c.line else 9999)
                taken = {id(o) for _, o in placed}
                stray = sum(id(o) not in taken for o in strong)
                rank = [option.index(c.key) for c in cards if c.line]  # cards are always in recipe order
                builds.append({"key": key, "line": line,
                               "doubt": doubt + 2 * stray + 2 * (rank != sorted(rank)) + sum(c.line is None for c in cards),
                               "cards": cards, "recipe": recipes[0] if recipes else None, "recipe_read": read})
        tops = sorted(o[2] for o in strong)
        loose = []  # cards that can be bought one by one even if the column's item stays unknown
        for line in strong:
            word = max((n for n in names_of(catalog) if n in flat(line[0])), key=len)
            key = next((k for k in names_of(catalog)[word] if k in likely), names_of(catalog)[word][0])
            bottom = next((t for t in tops if t > line[2]), floor)
            loose.append(Card(catalog, slug, key, line, bottom, column, center, owned, floor, foreign))
        result.append({"total": total, "builds": builds, "titles": titles, "loose": loose})
    return result


def find_inflation(catalog, parsed, offers):
    """Inflation percent that explains the most numbers on screen -> (percent, how many numbers)."""
    votes = Counter()
    for inflation in range(MIN_INFLATION, MAX_INFLATION + 1):
        for column in filter(None, parsed):
            best = min(column["builds"], key=lambda b: b["doubt"], default=None)
            for card in best["cards"] if best else ():
                if card.read is not None:
                    first = next((c for c in card.choices(inflation) if c[1] == card.read), None)
                    votes[inflation] += 0 if first is None else max(.25, 1 - first[0] / 4)
            if best and best["recipe"] and best["recipe_read"]:
                votes[inflation] += best["recipe_read"] == cost_of(catalog.items[best["recipe"]]["cost"], 0, inflation, 0)
        votes[inflation] += sum(o["read"] == cost_of(o["base"], 0, inflation, 1) for o in offers if o["base"])
    best = max(votes, key=lambda k: (votes[k], -abs(k), k), default=0)
    return best, votes[best]


def solve(catalog, build, total, inflation, owned):
    """Reconciles the cards with TOTAL -> (doubt, [choice or None], recipe, total, note)."""
    cards, recipe = build["cards"], build["recipe"]
    if total is None and not any(c.line for c in cards) and not build["recipe_read"]:
        return 2, [None] * len(cards), None, None, "no total"  # nothing but the title is visible: no number is written
    if recipe:
        price = cost_of(catalog.items[recipe]["cost"], 0, inflation, 0)
        read = build["recipe_read"]
        wrong = 0 if read == price else .3 if read is None else digits_lost(read, price) or 4
        recipes = [(wrong, price), (.2 if recipe in owned and read is None else 5, 0)]
        cheap = cost_of(catalog.items[recipe]["cost"], 0, inflation, 1)
        recipes.append((1 if read == cheap else 5, cheap))  # recordings never show a discounted recipe: TOTAL must confirm
    else:
        recipes = [(0, 0)]
    alone = [c.alone(inflation) for c in cards]
    first_recipe = min(recipes)
    ways = []  # (doubt, choices, recipe, total)
    if total is not None:
        lists = []
        for card in cards:
            choices = card.choices(inflation)
            lists.append([c for c in choices if c[0] <= choices[0][0] + 3][:12])
        for picks in product(*lists):
            need = total - sum(p[1] for p in picks)
            for doubt, price in recipes:
                if price == need:  # "More Discounts" upgrade: in 0.8% of columns two cards are discounted at once
                    several = max(0, sum(p[3] for p in picks) - 1)
                    ways.append((doubt + several + sum(p[0] for p in picks), picks, price, total))
    if all(alone) and first_recipe[0] < 1:  # perhaps it is TOTAL that was misread
        whole = sum(a[1] for a in alone) + first_recipe[1]
        # TOTAL is printed large, its digits are rarely confused: a one-digit difference is often a card's new price that stayed covered
        wrong = 1 if total is None else {1: 1, 2: 3}.get(digits_lost(total, whole))
        if wrong and whole:
            ways.append((sum(a[0] for a in alone) + first_recipe[0] + wrong, alone, first_recipe[1], whole))
    if ways:
        best = min(ways, key=lambda w: w[0])
        near = [w for w in ways if w[0] <= best[0] + 1]
        if best[0] - sum(c.line is None for c in cards) <= 4:
            agreed = [best[1][i] if len({w[1][i][1] for w in near}) == 1 else None for i in range(len(cards))]
            recipe_price = best[2] if len({w[2] for w in near}) == 1 else None
            whole = best[3] if len({w[3] for w in near}) == 1 else None
            return best[0], agreed, recipe_price, whole, "toplam" if whole != total else None
    if total is None:
        return 2, alone, first_recipe[1] if first_recipe[0] < 1 else None, None, "no total"
    # Contradiction: only cards whose price, rarity and arrow agree remain. A price without an arrow, if the card
    # below is not adjacent, may also be an old price whose new price stayed covered.
    kept = [a if a and a[0] < 1 and (c.arrow or c.plain or not a[1]) else None for a, c in zip(alone, cards)]
    return 8, kept, build["recipe_read"] if first_recipe[0] == 0 else None, None, "conflict"


def finish_card(card, pick, name, warnings, whole=False):
    """Final form of the card from the chosen price. whole: no unseen card in the column, so the heights are reliable."""
    # The price difference tells the augment and its rarity; the strip may be unread or someone else's.
    rarity = pick[2] if pick and pick[1] else card.rarity
    augment = None
    if card.ability and not (pick and pick[1] and rarity is None):
        # If the price was not read, rarity comes first from the stat's number, then from the strip: the strip may be the tooltip's
        guess = read_augment(card.ability, card.texts, None) if not (pick and pick[1]) else {"rarity": None}
        augment = guess if guess["rarity"] else read_augment(card.ability, card.texts, rarity)
    elif rarity is not None:
        augment = {"ability": None, "stat": None, "amount": None, "rarity": RARITIES[rarity]}
        warnings.append(f"{name}: augment name not readable")
    penalties = []
    for stat, amount in card.penalties:
        value = checked_penalty(stat, amount, rarity if augment else None)
        penalties.append({"stat": stat, "amount": value})
        if value is None:
            warnings.append(f"{name}: {stat}: penalty number not readable" if stat else f"{name}: penalty text not readable")
    # A penalty strip lengthens the card: the next card is 100-110 pixels below the rarity strip instead of 65-75, and 220 below the
    # start of a card without an augment instead of 97. Any other gap means something unseen in between.
    gap = card.bottom - (card.strip if augment and card.strip else card.line[2])
    if card.bottom >= card.floor:
        tall = strange = False
    elif augment:
        tall, strange = bool(card.strip) and 95 < gap < 130, not card.strip or gap > 90
    else:
        tall, strange = whole and 205 < gap < 245, gap > 130
    if not penalties and (card.eldritch or tall):
        penalties.append({"stat": None, "amount": None})
        warnings.append(f"{name}: penalty text not readable")
    cut = card.bottom >= card.floor and (card.strip or card.line[2] + (155 if augment else 0)) > card.floor - 65
    if not penalties and (cut or strange or card.covered or card.below):
        warnings.append(f"{name}: bottom of the card is hidden, there may be a penalty")
    owned = bool(pick and pick[1] == 0)
    price = pick[1] if pick and not owned else None
    if pick is None:
        warnings.append(f"{name}: price not certain (read {card.read})")
    found = {"key": card.key, "line": card.line, "price": price, "base": card.base, "owned": owned,
             "discount": bool(pick and pick[3]), "augment": augment, "penalties": penalties}
    if price is not None and price != card.read:
        found["repaired"] = True
    return found


def read_columns(catalog, parsed, inflation, owned, warnings):
    columns = []
    for number, column in enumerate(parsed, 1):
        if column is None:
            if any(parsed):
                warnings.append(f"column {number} is hidden")
            continue
        solved = [(build["doubt"] + result[0], -len(build["cards"]), n, build, result)
                  for n, build in enumerate(column["builds"])
                  for result in [solve(catalog, build, column["total"], inflation, owned)]]
        solved.sort(key=lambda s: s[:3])
        problem = "title not recognised"
        if solved:
            doubt, _, _, build, (_, picks, recipe, total, note) = solved[0]
            name = catalog.items[build["key"]]["name"]
            rival = next((s[3]["key"] for s in solved[1:] if s[3]["key"] != build["key"] and s[0] - doubt < 1), None)
            unseen = any(c.line is None for c in build["cards"])
            blank = build["doubt"] >= 1 and all(c.line is None for c in build["cards"]) and flat(name) not in flat(
                build["line"][0] if build["line"] else "")
            # If the title was not read, only a complete set of cards and a matching total prove the name.
            problem = (f"{name} or {catalog.items[rival]['name']}, unclear which" if rival else
                       f"{name} possible, not enough evidence" if blank or build["line"] is None and (note or unseen) else None)
        if problem:
            warnings.append(f"column {number}: {problem} (TOTAL {column['total']})")
            cards = [finish_card(c, c.alone(inflation), f"column {number} / {catalog.items[c.key]['name']}",
                                 warnings) for c in column["loose"]]
            columns.append({"key": None, "title_line": next(iter(column["titles"]), None), "total": None,
                            "cards": cards, "recipe": None})
            continue
        if note == "conflict":
            warnings.append(f"{name}: the cards do not add up to TOTAL {column['total']}")
        entry = {"key": build["key"], "title_line": build["line"], "total": total, "cards": [],
                 "recipe": recipe or None}
        if note == "toplam" and total is not None:
            entry["repaired"] = True
        elif note == "toplam":
            warnings.append(f"{name}: TOTAL {column['total']} conflicts with the cards, unclear which is wrong")
        elif note == "no total":
            warnings.append(f"{name}: TOTAL not readable")
        hidden, whole = [], all(c.line for c in build["cards"])
        for card, pick in zip(build["cards"], picks):
            label = f"{name} / {catalog.items[card.key]['name']}"
            if card.line is None:
                hidden.append({"key": card.key, "price": pick[1] or None if pick else None,
                               "owned": bool(pick and pick[1] == 0)})
                warnings.append(f"{label}: card is not visible")
                continue
            entry["cards"].append(finish_card(card, pick, label, warnings, whole))
        if hidden:
            entry["hidden"] = hidden
        columns.append(entry)
    return columns


# --- right panel, bottom bar, top text ---------------------------------------------------------------------

def head_y(lines, word, low, high):
    return next((o[2] for o in lines if o[1] > 1900 and low < o[2] < high and similar(flat(o[0]), flat(word)) >= .8), None)


def parse_offers(catalog, lines):
    """Limited time offers: the title and the price 60 pixels below."""
    top = head_y(lines, "limited time offer", 330, 520)
    if top is None:
        return []
    known, found = offers_of(catalog), []
    panel = [o for o in lines if 1980 < o[1] < 2260 and top + 20 < o[2] < 940]
    for line in sorted(panel, key=lambda o: o[2]):
        word = flat(line[0])
        if len(word) < 4 or line[1] > 2160 or line[2] > 760 or numbers(line[0]) or re.search(r"\bOF+$|:", line[0]):
            continue
        ends = [n for n in known if len(word) >= 5 and n.endswith(word)]
        if not 1995 < line[1] < 2030 and (not ends or word in known):
            continue  # offer names start at x 2008; text elsewhere is either a half name or a tooltip
        name = word if word in known else ends[0] if len(ends) == 1 else max(known, key=lambda n: similar(n, word))
        sure = name == word or ends == [name] or similar(name, word) >= .78
        key, title, base, kind = known[name] if sure else (None, line[0], None, "item")
        strip = sorted((o for o in panel if 45 < o[2] - line[2] < 75 and re.search(r"\d", o[0])), key=lambda o: o[1])
        read, _ = read_price(" ".join(o[0] for o in strip))
        tag = any(20 < line[2] - o[2] < 50 and o[1] > 2180 and "OF" in o[0] for o in panel)
        if not sure and read is None and not tag:
            continue
        found.append({"key": key, "name": title, "base": base, "kind": kind, "line": line, "read": read, "tag": tag})
    return found


def read_offers(catalog, offers, inflation, warnings):
    result = []
    for offer in offers:
        read, price, repaired = offer["read"], None, False
        if not offer["base"] and read is not None:  # half a name ("ARCANE", "GUARD"): take the only candidate whose price matches
            word = flat(offer["name"])
            fits = {v for n, v in offers_of(catalog).items() if (n.startswith(word) or n.endswith(word) or similar(n, word) >= .6)
                    and cost_of(v[2], 0, inflation, 1) == read}
            if len(fits) == 1:
                offer["key"], offer["name"], offer["base"], offer["kind"] = fits.pop()
        if offer["base"]:
            real = cost_of(offer["base"], 0, inflation, 1)
            if read == real or read is not None and digits_lost(read, real):
                price, repaired = real, read != real
            elif read is None and offer["tag"]:  # if the tag is still there it was not sold, its price follows from the formula
                price, repaired = real, True
        entry = {"key": offer["key"], "name": offer["name"], "price": price, "line": offer["line"], "kind": offer["kind"]}
        if repaired:
            entry["repaired"] = True
        if price is None:
            warnings.append(f"{offer['name']}: limited offer price " + (
                "missing, may be sold" if read is None else f"{read} does not match the expected one"))
        result.append(entry)
    return result


def read_panel(catalog, hero, lines, warnings, inflation=0):
    """Single augment at top right; its cost is twice the one on a card. Not affected by inflation, Asmodeal's discount does apply."""
    def prices_at(drop):
        return [(2 * cost * (100 - drop) + 50) // 100 for cost in COSTS]
    top = head_y(lines, "augments", 130, 200)
    if top is None:
        return None
    if any(re.search(r"yuva\s+se|choose a socket", o[0].lower()) for o in lines):
        warnings.append("socket window is open: the augment on the panel was bought")
        return None
    bottom = head_y(lines, "limited time offer", 330, 520) or top + 235
    panel = [o for o in lines if 1920 < o[1] < 2200 and top + 30 < o[2] < bottom - 8]
    prices = [(n, o) for o in panel if 2030 < o[1] < 2075 and not re.search(r"[A-Za-z+\-]{2}|[+%]", o[0])
              for n in numbers(o[0])[:1]]
    ability, texts, rarity, penalties, _, strip = read_block(
        catalog, hero_slug(hero), [o for o in panel if all(o is not p for _, p in prices)], 1933, 2088)
    if ability is None:
        if panel:
            warnings.append("augment panel not readable")
        return None
    read = prices[-1][0] if prices else None
    # the inflation penalty (+4%) taken while a discount is active does not affect the augment panel: 450 was read and mistaken for 470
    own, cheap = ACCOUNT["panel"], max(0, -inflation)
    drops = [own + cheap, *(p + c for c in dict.fromkeys((cheap, 0, 10)) for p in (own, *PANEL_CUTS))]
    drop = next((d for d in drops if read in prices_at(d)), drops[0])
    costs = prices_at(drop)
    if read in costs and drop in PANEL_CUTS and not cheap:
        ACCOUNT["panel"] = drop
    if rarity is None and read is not None:
        rarity = next((n for n, cost in enumerate(costs) if cost == read), None)
    price = costs[rarity] if rarity is not None and (
        read is None or read == costs[rarity] or digits_lost(read, costs[rarity])) else None
    if price is None:
        warnings.append(f"augment panel: price not certain (read {read})")
    first = min((o for o in panel if similar(flat(o[0]), flat(ability[0])) >= .75), key=lambda o: o[2],
                default=min(panel, key=lambda o: o[2]))
    found = {**read_augment(ability, texts, rarity), "price": price, "line": first,
             "penalties": [{"stat": s, "amount": checked_penalty(s, a, rarity)} for s, a in penalties]}
    if not penalties and strip and prices and prices[-1][1][2] - strip > 60:
        found["penalties"].append({"stat": None, "amount": None})
        warnings.append("augment panel: penalty text not readable")
    elif not penalties and not (strip and prices):
        warnings.append("augment panel: bottom is hidden, there may be a penalty")
    if price is not None and price != read:
        found["repaired"] = True
    return found


def read_craftable(catalog, lines, owned, inflation, warnings):
    """"Craftable from inventory": only the recipe price of items whose components are held."""
    head = next((o for o in lines if "craftable" in o[0].lower()), None)
    if not head:
        return []
    ready, bag = {}, Counter(owned)
    for key, item in catalog.items.items():
        for option in item["options"]:
            solid = [p for p in option if p in catalog.items and not catalog.items[p]["recipe"]]
            if solid and not item["recipe"] and not Counter(solid) - bag:
                ready[key] = cost_of(sum(catalog.items[p]["cost"] for p in option if p not in solid
                                         and p in catalog.items), 0, inflation, 0)
    every = {cost_of(i["cost"], 0, inflation, 0) for i in catalog.items.values() if i["recipe"]}
    found = []
    for line in sorted(lines, key=lambda o: o[1]):
        if (abs(line[2] - head[2]) > 14 or not head[1] + head[3] < line[1] < 1900
                or not re.fullmatch(rf"\W*(?:{NUMBER})\D{{0,4}}", line[0])):
            continue
        read = numbers(line[0])[0]
        keys = [k for k, cost in ready.items() if cost == read] or [k for k, cost in ready.items() if digits_lost(read, cost)]
        price = ready[keys[0]] if len(keys) == 1 else read if read in every else None
        if len(keys) != 1:
            warnings.append(f"craftable {read}: unclear which item")
        found.append({"key": keys[0] if len(keys) == 1 else None, "price": price, "line": line,
                      **({"repaired": True} if price not in (None, read) else {})})
    return found


def reroll_rates(price, act=None):
    """At which rate (95: discounted, 100) is this price a known reroll step? Empty if none."""
    bases = REROLL_BASE if act is None else REROLL_BASE[act - 1:act]
    steps = [base + 15 * n + 5 * n * n for base in bases for n in range(16)]
    return [rate for rate in (95, 100) if price in {step * rate // 100 for step in steps}]


def read_bar(lines, gold, act, warnings):
    """Bottom bar: gold and reroll."""
    bar = [o for o in lines if 1150 < o[2] < 1205 and 1000 < o[1] < 1560]
    reroll = {"free": 0, "price": None, "line": None}
    counts = []
    for line in bar:
        button = re.search(r"d.{1,2}[ktj]+.{1,4}\s+d\w+.{1,3}\w+|re-?\s?roll|free", line[0].lower())
        place = 1195 < line[1] < 1275 or line[1] < 1150 and line[1] + line[3] > 1300  # sometimes read as one line with the gold
        if re.search(r"re-?\s?roll|free", line[0].lower()) or place and ":" not in line[0] and (button or re.search(r"[DC][^\d]{6}", line[0])):
            reroll["line"] = line
            free = re.search(r"fre(?:e\s*\(?\s*(\d)?|$)", line[0].lower())  # "FREE", "FREE (I)", cut-off "FRE": at least one free reroll
            if free:
                reroll["free"] = int(free[1] or 1)
            tail = re.search(r"(\d{1,2}[.,]\s?\d{3}|\d{2,4})\D{0,3}$", line[0])
            if tail and not free:
                reroll["price"] = int(re.sub(r"\D", "", tail[1]))
        if line[1] < 1150 and line[4] > 21:  # gold is printed large; small numbers belong to the tooltip
            counts += numbers(line[0][:12])[:1]
    if reroll["line"] and not reroll["free"] and reroll["price"] is None:
        beside = [numbers(o[0])[0] for o in bar if 1390 < o[1] < 1480 and abs(o[2] - reroll["line"][2]) < 8
                  and re.fullmatch(r"\W*(\d{1,2}[.,]\d{3}|\d{2,4})\D{0,3}", o[0])]
        reroll["price"] = beside[0] if beside else None
        if not beside:
            warnings.append("reroll price not readable")
    if reroll["price"] is not None and reroll["price"] < 47:  # the cheapest is 47; a smaller one is a half-covered number
        warnings.append(f"reroll price not readable ({reroll['price']})")
        reroll["price"] = None
    if reroll["price"] is not None:
        # 17% of players lack the "Cheaper Rerolls" upgrade (5%); which case applies is learned from the screen
        rates = reroll_rates(reroll["price"], act)
        if not rates:
            warnings.append(f"reroll price {reroll['price']} is not a known step")
        elif len(rates) == 1 and act is not None:
            economy.REROLL_DISCOUNT = rates[0] / 100
    corner = [numbers(o[0])[0] for o in lines if 2330 < o[1] < 2480 and 1360 < o[2] < 1412 and o[4] > 21 and numbers(o[0])]
    counts += corner[:1]
    if not counts:
        return reroll, None
    if gold in counts:
        return reroll, gold
    best = max(counts, key=lambda n: (counts.count(n), len(str(n))))
    if gold is not None:
        if str(gold).endswith(str(best)):
            return reroll, gold
        warnings.append(f"gold on screen {best}, reported by the game {gold}")
        if len(counts) < 2 or counts[0] != counts[1]:
            return reroll, None  # single counter: its digit may be covered or it may be another number
    return reroll, best


def read_life(lines, warnings):
    head = next((o for o in lines if o[1] > 1990 and 920 < o[2] < 1000 and flat(o[0]) == "iives"), None)
    price = next((o for o in lines if 2000 < o[1] < 2110 and 1085 < o[2] < 1125 and numbers(o[0])), None)
    full = any(1985 < o[1] < 2110 and 1085 < o[2] < 1125 and re.match(r"at\s+m", o[0].lower()) for o in lines)
    value = numbers(price[0])[0] if price else None
    # 500 + 100 * difficulty, at most 800; the "Cheaper Lives" upgrade lowers it by 15% (no other step in 9,852 players,
    # inflation and Asmodeal do not apply)
    if value is not None and value not in (500, 600, 700, 800, 425, 510, 595, 680):
        warnings.append(f"life price {value} is outside the expected range")
        value = None
    if not (head or price or full):
        return {"price": None, "line": None, "max": False}
    return {"price": value, "line": price or head, "max": full and value is None}


def read_stage(lines):
    """"SIRADAKİ: SAHNE 2-3" ("next: act 2-3") -> act 2, step 3; final step 4, sideshow step 5. round: order in the game (1-15)."""
    text = " ".join(o[0] for o in sorted(lines, key=lambda o: o[1]) if 80 < o[2] < 115 and 1140 < o[1] < 1430)
    hit = re.search(r"([123])\s?-\s?([123])\b", text)
    if hit:
        act, step = int(hit[1]), int(hit[2])
    elif final := re.search(r"([123])\s*[:.]?\s*F.{0,2}NAL", text):
        act, step = int(final[1]), 4
    elif side := re.search(r"(?:YAN\s+G|SIDES).*?(\d)?$", text.upper()):
        act, step = int(side[1] or 0) or None, 5
    else:
        return {"act": None, "step": None, "round": None}
    return {"act": act, "step": step, "round": act and (act - 1) * 5 + step}


def read_shop(catalog, hero, lines, gold=None, owned=()):
    """OCR lines -> shop state. A price that is not certain becomes None and is written to "warnings"."""
    warnings, hero, owned = [], hero or "", owned or ()
    learn_sale(lines)
    parsed = parse_columns(catalog, hero, lines, owned)
    offers = parse_offers(catalog, lines)
    inflation, support = find_inflation(catalog, parsed, offers)
    if infer_sale(offers, inflation):
        inflation, support = find_inflation(catalog, parsed, offers)
    if any(parsed) and support < 3:
        warnings.append(f"inflation rests on weak evidence ({inflation}%, {support:g} numbers)")
    stage = read_stage(lines)
    reroll, shown = read_bar(lines, gold, stage["act"], warnings)
    life = read_life(lines, warnings)
    if any(parsed):  # a section left under the tooltip must not be taken as missing
        for seen, part in ((head_y(lines, "augments", 130, 200), "augment panel"),
                           (head_y(lines, "limited time offer", 330, 520), "limited offer panel"),
                           (reroll["line"], "reroll button"), (life["line"] or life["max"], "lives panel")):
            if not seen:
                warnings.append(f"{part} is hidden")
    return {"columns": read_columns(catalog, parsed, inflation, owned, warnings),
            "augment_offer": read_panel(catalog, hero, lines, warnings, inflation),
            "limited": read_offers(catalog, offers, inflation, warnings),
            "craftable": read_craftable(catalog, lines, owned, inflation, warnings),
            "reroll": reroll, "life": life, "stage": stage,
            "gold": shown, "inflation": inflation, "warnings": warnings}
