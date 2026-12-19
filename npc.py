"""NPC offers: which card to take. Values combine two sources: books/<hero>.json -> "npc" (3 million games) and
replays of 2,049 matches (among players with the same gold, lives, items and account upgrade)."""
import json
import re
from functools import lru_cache
from pathlib import Path

import matcher
import reader

HERE = Path(__file__).parent
# card title on screen -> row in the table (from the game's dark_carnival_game_mode_english.txt)
CARDS = {
    "Crumpy": {"Rare Souvenir Augment": "Souvenir Augment", "Legendary Souvenir Augment": "Souvenir Augment"},
    "Pogo": {"Random Augment": "Random Augment", "Augment Upgrader": "Augment Upgrader", "Augment Cleanser": None},
    "Tubby": {"Grow Augment": "Grow", "Shrink Augment": "Shrink", "Take the Gold": "Gold"},
    "Fortuna": {"Reach for the Chest": "Gamble 100-1000", "Safe Option": "Safe 300 gold"},
    "Doozy": {"+1 Item Charge augment": "+1 Item Charge", "Augment Amplifier": "Augment Amplifier"},
    "Eggmund": {"Take the Egg": "Take the Egg", "Turn in the Egg": "teslim", "Double or Nothing": "Double or Nothing"},
    "Keeno": {"Cooldown Reduction Augment": "Cooldown", "Area of Effect Augment": "Area of Effect", "Take the Gold": "Gold"},
    "Bashy": {"Glass Cannon Augment": "Glass Cannon", "Take the Gold": "Gold"},
    "Splashy": {"Plunge Augment": "Plunge (30 swap)", "Splash Augment": "Splash (10 swap)", "Take the Gold": "Gold"},
    "Zappy": {"Spell Amplification Augment": "Spell Amp", "Magic Resistance Augment": "Magic Resist", "Take the Gold": "Gold"},
    "Asmodeal": {"Gold": "Life for Gold", "Hexed Bargain Augment": "Life for Discount", "Unwavering Condition": "Life for Unwavering"},
    "Shifty": {"Fill Augment Slots": "Fill Slots"}, "Smitty": {"Tune Augments": "Tune Augments"},
    "Recycleseus": {"Scrap Item": "Scrap Item"}, "Ditto": {"Duplicate Augment": "Duplicate"},
    "Rubick": {"Purchase the Tome": "Tome of Aghanim", "Purchase the Scroll": "Scroll of Aghanim"},
}
FIXED = {"teslim": 1.4}   # JUDGMENT: the egg breaks if you die; safer than waiting for double
# Tested on 64k choices: the table's overall average is twice the truth (1 point is worth 0.45 ±0.07), while its per-hero deviation
# predicts nothing (0.00 ±0.05). So the hero rows are not used; the rows are the weighted mean of 0.45 x table and the measurement.
# Souvenir Augment was +6 in the table, -0.7 ±1.4 in the measurement: counted equal to a souvenir
SCALE = .45
MEASURED = {
    "Shifty": {"Fill Slots": 0.0},  # 0 ±1.5 on random draws; on top of that, 0.28 ±0.07 lives behind three rounds later
    "Smitty": {"Tune Augments": -0.4},
    "Bashy": {"Glass Cannon": 1.9, "Gold": -1.3},
    "Ditto": {"Duplicate": 1.6},  # whether a match has it is random: +1.6 ±1.0 per person (the picked-vs-passed gap of +7.6 was inflated)
    "Doozy": {"+1 Item Charge": 0.6, "Augment Amplifier": 3.9},
    "Eggmund": {"Double or Nothing": 1.3, "Take the Egg": 4.6},
    # takers against leavers: the lost life slot is already in these numbers (17 Dec: it was subtracted once more and "LEAVE" was shown for
    # the 10% discount before the first boss). Discount: +4.9 ±4.1 (1,324 offers), before the first boss +9.0 ±6.8; gold -1.2 ±4.1
    "Asmodeal": {"Life for Gold": -1.8, "Life for Discount": 1.5, "Life for Unwavering": -4.5},
    "Fortuna": {"Safe 300 gold": -0.9, "Gamble 100-1000": 3.8},
    "Recycleseus": {"Scrap Item": 1.5},  # free since 7026; +2.7 ±1.1 less a margin for doubt
    "Pogo": {"Augment Upgrader": 3.8, "Random Augment": -3.2},
    "Crumpy": {"Souvenir Augment": 0.3},
    "Splashy": {"Gold": 2.7, "Plunge (30 swap)": -2.1, "Splash (10 swap)": -1.5},
    "Keeno": {"Area of Effect": -2.7, "Cooldown": -0.7, "Gold": 1.8},
    "Tubby": {"Gold": 0.2, "Grow": 1.3, "Shrink": -1.0},  # grow beat the gold by 4.4 ±2.6 (2,800 choices, state and hero removed); its speed cost fell 25 -> 15 on 11 December
    "Zappy": {"Gold": -0.3, "Magic Resist": 0.5, "Spell Amp": 0.3},
}


def keepsake_augment(held, best, late):
    """Win points of "Souvenir Augment" over the best souvenir on offer. held: mean value of the souvenirs in hand, best: value of the best
    one offered (0-100, corrected as below), late: after the second boss, where the augment is legendary instead of rare. Fitted on 16,287
    choices with the state before the choice removed: -1.3 ±0.4 per 10 points of the offered one, +0.9 ±0.4 per 10 of the held ones."""
    return (-.8 if late else -2.2) - 1.3 * (best - 55) / 10 + .9 * (held - 60) / 10


# Correction added to the souvenir score (0-100): the offered-and-picked vs passed difference over 182 souvenirs, shrunk to a third and
# capped at ±9 (the two halves of the data agree in direction in all 12 splits, correlation 0.17).
# 10 points is about 2 win points at the start (+2.1 ±0.4 in random triples), 0-1 at Crumpy
SOUVENIRS = {
    "Keen Beacon": 9, "Aviator's Radio": -9, "Xin's Flame": -9, "Rigwarl's Backplate": -7,
    "Unicycle": -3, "Nightsilver Glaive": -7, "Sunbreeze Twine": 7, "Old Pebble": -9,
    "Slom Whistle": -4, "Nishai Totem": -9, "Trample Claws": -9, "Shopkeeper's Favor": 9,
    "Staff of the Scion": 9, "Jaw of the Vile": 9, "Claszureme Cloak": -3, "Phoenix Ash": 9,
    "Stormcrafter's Armor": -9, "Resonant Uchigatana": -6, "Azwraith's Spear": -6, "Yurnero's Katana": 9,
    "Trick Hatchets": -8, "Axe": -7, "Zaru'Kina Cape": 5, "Paragon's Hammer": 9,
    "Veil of Avernus": 5, "Shadow Priest's Chasuble": 9, "Gatling Core": -4, "Admiral's Cutlass": 7,
    "Hypnotic Salts": -3, "Side Gunner": 5, "Ball of Light": 6, "Aziyog Scythe": -3,
    "Razzil's Midas Tonic": 7, "Voodoo Staff": 9, "Lightning General's Hat": -4, "Nothl Spear": -3,
    "Bright Feather": 9, "Slyrak's Heart": -9, "Fundamental Threads": 9, "Aiushtha's Pendant": 9,
    "Olympian Gauntlets": -4, "Squirrel Scope": -9, "Wingman's Badge": 4, "Chaotic Sacrifice": -7,
    "Ishkafel's Kaleidoscope": -4, "Gorgon's Gem": 9, "Spectral Prowlers": 9, "Quantum Knuckles": 3,
    "Skeletal Grimoire": 4, "Lifeline Chain": -8, "Sol Apex Mirror": -4, "Barbed Plate": -6,
    "Fishing Pole": 9, "Calming Mask": 6, "Reverberating Gloves": 5, "Nesting Urn": -5,
    "Deadeye Flintlocks": -4, "Revenant Charm": -9, "Frogling Bell": -4, "Flak Bombs": -7,
    "Rocket Rig": 5, "Frostburn Skull": 9, "Tiny Boat": -9, "Veilwalker's Shroud": 5,
    "Bronze Legion Emblem": -4, "Drum Magazine": -9, "Fertile Wraps": -9, "Executioner's Whetstone": -7,
    "Bloody Stew": 6, "Whirlwind Rig": -6, "Pyrebrand": 5, "Brightest Core": -4,
    "Napalm Array": 9, "Warped Saw": -4, "Bombastic Ordnance": -9, "Berserker's Kit": -9,
    "Legion Standard": -9, "Training Scope": 7, "Miniature Igloo": -5, "Medic Spring": -7,
    "Smoldering Soul": -4, "Dragon Wings": -9, "Dragon Shells": 7, "Frosty Locket": 5,
    "Gleaming Hammer": -8, "Pocket Mirror": 5,
}
# offers that ask for an item: recommended only at a clear gain, since which item will be given is unknown
NEEDS_ITEM = {"Scrap Item": 2.5, "Fill Slots": 1.0, "Tune Augments": 2.0, "Duplicate": 0.0}
# prices that were the same in every recording and replay
PAID = {("Doozy", "+1 Item Charge augment"): 2000, ("Doozy", "Augment Amplifier"): 1000, ("Ditto", "Duplicate Augment"): 1600}
LEAVE = 0.0               # "Leave" if no card beats this


def plain(text):
    return matcher.fold(re.sub(r"\W", "", matcher.norm(text)))


@lru_cache(None)
def averages():
    """{(npc, row): average over all heroes}"""
    found = {}
    for path in (HERE / "books").glob("*.json"):
        for name, rows in json.loads(path.read_text(encoding="utf-8")).get("npc", {}).items():
            for row, value in rows.items():
                if value is not None:
                    found.setdefault((name, row), []).append(value)
    return {k: sum(v) / len(v) for k, v in found.items()}


def who(lines):
    """NPC name at the top left of the panel; None if there is no panel. "Talk to Crumpy" in the quest list does not count, nor the small
    name over a unit in the fight (18 Dec: "Pogo", the cart to defend, made every fight frame a choice screen and was sent to the AI):
    the panel writes the name in large letters, at least 18 pixels a letter (measured 22-31 on 180 panels, the name plate 13-15)."""
    for text, x, y, *size in lines:
        if 380 < x < 900 and 300 < y < 520:
            for name in CARDS:
                if plain(text) == plain(name) and (not size or size[0] >= 18 * len(plain(name))):
                    return name
    return by_cards(lines)


def by_cards(lines):
    """If the fancy NPC name was misread ("FENO", "ODEAL"; common at 1080p), recognize it by its cards: one title unique to it is enough."""
    if any(re.search(r"o?tal\s*[:;.]", o[0].lower()) and o[2] < 420 for o in lines):
        return None  # shop: the "Augment Upgrader" on the right is a limited time offer
    if any(re.search(r"^sat\S* f[iı]yat|^sell price", o[0].lower()) for o in lines):
        return None  # tooltip of an item in the inventory ("Unwavering Condition" named Asmodeal and the screen was sent to the AI model)
    band = [o for o in lines if titled(o) and o[1] < 1950 and reader.capital(o[0])]
    texts = {plain(o[0]) for o in band}
    for o in band:  # title split over two lines: "COOLDOWN REDUCTION" + "AUGMENT" (the first alone is the stat name in the tooltip)
        texts |= {plain(o[0] + q[0]) for q in band if 20 < q[2] - o[2] < 45 and abs(q[1] + q[3] / 2 - o[1] - o[3] / 2) < 40}
    hits = {name: {t for t in titles if len(t) > 4 and plain(t) in texts} for name, titles in CARDS.items()}
    own = [name for name, found in hits.items() if any(sum(t in titles for titles in CARDS.values()) == 1 for t in found)]
    return own[0] if len(own) == 1 else None


def value(hero, name, row, deals=None):
    """Win-point difference; None if unknown. deals: {row: is there a suitable item to give} (bag.py)."""
    if row in FIXED:
        return FIXED[row]
    if row in (deals or {}):
        return blend(hero, name, row) if deals[row] else -1.0
    return None if (found := blend(hero, name, row)) is None else found - NEEDS_ITEM.get(row, 0)


def blend(hero, name, row):
    if row in MEASURED.get(name, {}):
        return MEASURED[name][row]
    mean = averages().get((name, row))
    return mean if mean is None else SCALE * mean


def price(lines, card):
    """Gold price of the card (the "1.000" line); 0 if free."""
    middle = card[1] + card[3] / 2
    for text, x, y, w, _ in lines:
        if 0 < y - card[2] < 420 and abs(x + w / 2 - middle) < 110 and re.fullmatch(r"\W*(\d{1,2}[.,]?\d{3}|\d{3})\W*\w?\W*", text):
            return int(re.sub(r"\D", "", text))
    return 0


def cost(lines, card, name, title):
    """price(), or the fixed price if the number was not read (17 Dec: a 1,000 gold card was marked with 198 gold in hand)."""
    return price(lines, card) or PAID.get((name, title), 0)


def gift(lines, card):
    """Gold the card gives for free ("Receive 250 gold."); 0 if none. A gamble ("100-1000") does not count."""
    middle = card[1] + card[3] / 2
    for text, x, y, w, _ in lines:
        hit = 0 < y - card[2] < 200 and abs(x + w / 2 - middle) < 110 and re.search(r"(?:receive|gain|kazan)?\D*\b(\d{3})\s*(?:gold|alt)", text.lower())
        if hit and not re.search(r"\d\s*-\s*\d|party|every", text.lower()):
            return int(hit[1])
    return 0


def titled(line):
    """Card title band (y 540-615 measured): the same names at y 480 and 1050 belong to the tooltip opened by the cursor."""
    return line[1] > 860 and 520 < line[2] < 660


# titles the Turkish client translates (seen on screen); the others stay in English
TURKISH = {"Geliştirme Artırıcı": "Augment Amplifier", "Büyüme Geliştirmesi": "Grow Augment", "Küçülme Geliştirmesi": "Shrink Augment",
           "Cam Top Geliştirmesi": "Glass Cannon Augment", "Büyük Dalış": "Plunge Augment"}


def title_of(name, text):
    """Card text -> title or None. In English "LI" is read as "U": SPELLAMPUFICATION, AUGMENTAMPUFIER. A Turkish title counts as its
    English one (18 Dec, Hoodwink: Doozy's "GELİŞTİRME ARTIRICI" was unknown, the 2,000 +1 charge card was marked over the Amplifier)."""
    def match(full):
        # the second word alone: "AUGMENT UPGRADER" wrapped and only "UPGRADER" was read (18 Dec: Pogo's best card was unknown, no advice)
        if text == full or len(text) >= 8 and (full.startswith(text) or text.startswith(full) or full.endswith(text)):
            return 1
        return max(reader.similar(full, text), reader.similar(full[:len(text) + 1], text)) if len(text) >= 8 else 0

    def fit(title):
        return max(match(plain(t)) for t in [title, *(tr for tr, en in TURKISH.items() if en == title)])
    best = max(CARDS[name], key=fit)
    return best if fit(best) >= .85 else None


def offers(hero, lines, gold, deals=None):
    """[(value, card line, name)] — the affordable ones; a card with unknown value stays in the list with None."""
    name = who(lines)
    if not name:
        return []
    found = []
    for line in lines:
        text = plain(line[0])
        title = titled(line) and reader.capital(line[0]) and len(text) >= 4 and title_of(name, text)
        if title and (gold or 0) >= cost(lines, line, name, title):
            found.append((value(hero, name, CARDS[name][title], deals), line, title))
    found = [f for f in found if not any(g[2] == f[2] and g[1][2] > f[1][2] for g in found)]  # the upper twin belongs to the tooltip
    titles = list(CARDS[name])
    # translated titles ("BÜYÜME GELİŞTİRMESİ" = Grow): cards are always in the same order. Crumpy's two titles never appear together,
    # its other cards are souvenirs: naming cards by position there would make a souvenir pass for an "augment"
    if found and len(found) < len(titles) and name != "Crumpy":
        top = found[0][1][2]
        row = sorted((o for o in lines if o[1] > 860 and abs(o[2] - top) < 22 and len(plain(o[0])) >= 4), key=lambda o: o[1])
        if len(row) == len(titles) and plain("Leave") not in {plain(o[0]) for o in row}:
            found = [(value(hero, name, CARDS[name][t], deals), o, t) for t, o in zip(titles, row) if (gold or 0) >= cost(lines, o, name, t)]
    return found


def leave(lines):
    return next((o for o in lines if o[1] > 860 and plain(o[0]) == plain("Leave")), None)
