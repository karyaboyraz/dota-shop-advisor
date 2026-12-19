"""Gold equivalent of augments, red (Eldritch) penalties and limited time offer tools.

One unit: the gold a strong player would give for it today. Buy decision: value > the extra fee on screen.

MEASURED from the file:
- List price per rarity 250/500/800/1200 (added to the card price, 2x in the single "Augments" offer);
  rarity weights of the single offer 60/25/12.5/2.5 (dark_carnival_game_mode.vdata).
- Each augment's four-tier numbers (npc_items_affixes.txt): the number and the rarity map one to one, so if OCR misses
  one the other is enough (three exceptions: Overpower "attacks", Gladiators "per unit kill", Midas Tonic "max gold").
- The penalty step per tier (dark_carnival_game_mode_modifiers.vdata: attack speed -5/-10/-15/-20 ...).
- Gold pool per round and the tools' shop prices (Upgrader 1500, Cleanser 1000, Shard 1400).
MEASURED from recordings (few samples): EARNED (1 run, 10 rounds), SIDESHOW (2 runs). "Shop Item Cost" applies to the
undiscounted price of every item on screen (augment fee included); it does not apply to a single augment. When a component
turns into a big item the penalty persists (Chainmail -> Witch Blade -> Parasma, 3% for 3 shops). The discount applies to the fee too.
JUDGMENT (not measured): the 0-100 ability values in tables/<hero>.json and the penalty unit prices, 50 = worth exactly the
list price, FIT, SOUVENIR, STAGE, ITEM_SHARE, HOST, OTHERS, and counting the Upgrader's list price as its value.

stage_round: the "SIRADAKİ" (up next) round on screen; (2, 3), "2-3", "SAHNE 2: FİNAL" (act 2 final), "YAN GÖSTERİ 1" (sideshow 1)
or only the act (2).
Round 4 = final, round 5 = sideshow. NOTE: in a plain number, 1-3 is the ACT; if economy.round_of gives the number n, pass
((n - 1) // 5 + 1, (n - 1) % 5 + 1). Several stat lines on a card are one augment: the values are not summed.
Unrecognized text returns None, does not raise.
"""
import json
import re
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import gamedata

HERE = Path(__file__).parent
EARNED = .94                      # measured: in the Muerta run 20288 was earned in 10 normal rounds, the pool was 21650
SIDESHOW = {5: 2900, 10: 3500}    # measured: sideshow income (2340 and 3450; 3500)
ITEM_SHARE = .85                  # judgment: the part of the money that goes to items (the rest: lives, reroll, single augment)
STAGE = (.7, 1.3)                 # judgment: an augment is worth little early in the run, a lot late (sockets full, gold plentiful)
FIT = (1, .9, .8, .5)             # judgment: the table's best 1st/2nd/3rd stat, a stat not in the list
SOUVENIR = .7                     # judgment: a souvenir augment is worth this fraction of the souvenir's table value (25: not in the list)
HOST = {"item base stats": .7, "item active ability": .25}  # judgment: the part of the item's price that grows with this stat
DAEDALUS = 1.1  # JUDGMENT: 100% Base Stats raises the average hit from 1.375x to 3.10x (88 / 30% / 225% in the file)
# judgment: number of other augments that get stronger. Amplifier raised from 3: +4.9 ±1.4 points for those who got it from the
# NPC, +3.9 ±3.0 when it appeared in the panel (before the final); with 3 its value never exceeded its price, so the plan never
# advised buying it (34-68% of winners do)
OTHERS = {"augment amplifier": 5.5, "adjacent amplifier": 2}
# Item Base Stats appears randomly in the panel; the 5,264 shops where it appeared were compared with those offering an
# ability augment: +3.6 ±1.0 points per purchase
# (act 3 +5.9 ±1.5, last shop +0.8 ±1.8). Until the last shop it is worth at least this multiple of its price
STATS, STATS_WORTH = "item base stats", 1.6
GENERIC = {"AbilityCooldown": "cooldown", "AbilityManaCost": "mana cost", "additional_levels": "levels",
           "AbilityCastRange": "cast range", "AbilityChargeRestoreTime": "charge restore time",
           "AbilityDamage": "damage", "AbilityCharges": "charges"}
PENALTIES = {"movement speed": "move_speed", "damage": "attack_damage", "spell amplification": "spell_amplification",
             "attack speed": "attack_speed", "health": "max_health", "mana": "max_mana",
             "shop item cost": "item_gold_cost", "strength": "strength", "agility": "agility",
             "intelligence": "intellect", "all stats": "all_stats"}
# Stat names translated in the Turkish client. The first group was seen in recordings, the second is a guess (other heroes).
TURKISH = dict(pair.split(":") for pair in (
    "sans:chance fazladan:bonus hasar:damage hasari:damage temel:base süre:duration süresi:duration "
    "yaricapi:radius menzili:range kullanma:cast inis:landing sersemletme:stun cekic:hammer ates:fire izi:trail "
    "saniye:second basina:per yanma:burn atim:pulse iyilestirme:heal yarma:swipe ezme:smash "
    "geri:knockback itme:knockback mesafesi:distance maks:max "
    "yaricap:radius menzil:range mesafe:distance hiz:speed hizi:speed saldiri:attack hareket:movement "
    "yavaslatma:slow zirh:armor can:health kritik:critical sayisi:count kalkan:barrier sekme:bounce "
    "patlama:explosion seviye:levels hedef:targets birikim:stack direnci:resistance büyü:spell toplam:total").split())


@lru_cache(20000)
def fold(text):
    """Lowercase, no Turkish letters, characters OCR confuses collapsed to one letter: "GEKlq" = "ÇEKİÇ", "SORE" = "SÜRE"."""
    text = re.sub(r"(?<=\w)-(?=\w)", "", text.replace("İ", "i")).lower()
    text = text.translate(str.maketrans("çğgqşöøüuåıl1|}$", "ccccsooooaiiiiss"))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def stem(word):
    return re.sub("inc$", "", fold(word))  # so "landing" and "land" count the same


WORDS = {fold(k): stem(v) for k, v in TURKISH.items()}


def translate(text):
    """Set of folded English words; Turkish words come from the dictionary."""
    found = set()
    for word in fold(text).split():
        near = max(WORDS, key=lambda w: SequenceMatcher(None, w, word).ratio())
        found.add(WORDS[near] if SequenceMatcher(None, near, word).ratio() >= .8 else stem(word))
    return found


@lru_cache(50000)
def alike(text, label):
    """Similarity of two texts, 0-1. A text with its start hidden ("ENT SPEED") is compared from the end."""
    text, label = fold(text), fold(label)
    if len(text) < 3:
        return 0
    cut = SequenceMatcher(None, text, label[-len(text):]).ratio() if len(text) >= 8 else 0
    return max(SequenceMatcher(None, text, label).ratio(), .95 * cut)


def closest(text, names, need=.8):
    best = max(names, key=lambda n: alike(text, n), default=None)
    return best if best and alike(text, best) >= need else None


def split_stat(text):
    """Screen line -> (label, number): "ŞANS: +9%" -> ("ŞANS", 9.0). None if the number was not read."""
    hit = re.match(r"(.*?)[\s:.]*([-+—–]?)\s*(\d+(?:[.,]\d+)?)\s*%?\s*$", text)
    if not hit:
        return text.strip(" :."), None
    return hit[1].strip(), float(hit[3].replace(",", ".")) * (-1 if hit[2] in ("-", "—", "–") else 1)


def tier_of(rarity):
    """0 common, 1 uncommon, 2 rare, 3 legendary; None if unread or Eldritch.
    A number also works: the tier (0-3) or the extra fee on the card (250/500/800/1200, 200/400/640/960 on a discounted card)."""
    if isinstance(rarity, (int, float)):
        if rarity in range(4):
            return int(rarity)
        price = rules()["price"]
        cut = [i for i in range(4) if abs(rarity / .785 - price[i]) < .05 * price[i]]  # the discount is 20-25% depending on the player
        return cut[0] if cut else min(range(4), key=lambda i: abs(price[i] - rarity)) if rarity > 150 else None
    text = fold(str(rarity or "")).replace(" ", "")
    if text == "sira":  # "SIRA DIŞI" (uncommon): "DIŞI" falls to the second line; "SIRADAN" (common) is read as one word
        return 1
    names = {"siradan": 0, "common": 0, "siradisi": 1, "uncommon": 1, "nadir": 2, "rare": 2,
             "efsanevi": 3, "legendary": 3}
    name = closest(text, names, .72)
    return names[name] if name else None


def round_index(stage_round):
    """Round order in the game file, 1-14. If unread, the middle of the run (2-2)."""
    if isinstance(stage_round, int) and stage_round > 3:  # cannot be an act: it is already the round order
        return min(14, stage_round)
    text, digits = fold(str(stage_round)), [int(n) for n in re.findall(r"\d", str(stage_round))]
    if re.search(r"\byan|side", text):
        digits = (digits or [1])[:1] + [5]  # OCR often reads only "YAN" of "YAN GÖSTERİ" (sideshow)
    elif re.search(r"\bf ?i? ?nai", text):  # OCR reads "F NAL"
        digits[1:] = [4]
    act, turn = (digits + [2])[:2] if digits and digits[0] in (1, 2, 3) else (2, 2)
    return min(14, (act - 1) * 5 + min(5, max(1, turn)))


@lru_cache(None)
def rules():
    """Numbers from the game files: prices, weights, gold pools, penalty steps, tool prices."""
    def read(name):
        return (gamedata.DATA / name).read_text(encoding="utf-8-sig", errors="replace")

    def numbers(key):
        return [float(n) for n in re.search(key + r" = \[(.*?)\]", mode)[1].split(",")]
    mode, changes = read("dark_carnival_game_mode.vdata"), read("dark_carnival_game_mode_modifiers.vdata")
    steps = {label: abs(float(re.search(rf"\teldritch_augment_{key} =.*?(?:Functions|Attributes) =\s*\{{\s*\w+ = (\S+)",
                                        changes, re.S)[1])) for label, key in PENALTIES.items()}
    items = {**gamedata._read("items.txt")["DOTAAbilities"], **gamedata._read("npc_items_custom.txt")["DOTAAbilities"]}
    tools = {"augment upgrader": "item_dark_carnival_socket_tool_upgrade",
             "augment cleanser": "item_dark_carnival_socket_tool_cleanse", "aghanims shard": "item_aghanims_shard"}
    return {"price": numbers("m_vecDefaultAffixGoldCosts"), "weight": numbers("m_vecEnchantmentScrollLevelWeights"),
            "pool": [int(n) for n in re.findall(r"m_nPerPlayerGoldPool = (\d+)", mode)], "penalty": steps,
            "tool": {name: int(items[key]["ItemCost"]) for name, key in tools.items()}}


@lru_cache(None)
def affixes():
    """({hero: [(ability names, {label: 4 numbers}, pool)]}, {general augment: 4 numbers}); souvenirs are on every hero."""
    tokens, common = gamedata._tokens(), {}
    slugs = sorted(gamedata.load_pools(), key=len, reverse=True)
    heroes, relic = {slug: [] for slug in slugs}, "item_dark_carnival_relic"
    bodies = {**gamedata._read("npc_items_affixes.txt")["DOTAAbilities"],
              **gamedata._read("npc_items_souvenir_affixes.txt")["DOTAAbilities"]}
    for key, body in bodies.items():
        names, labels, slug = [], {}, None
        for ability, values in body.get("AbilityValues", {}).items():
            if not isinstance(values, dict):  # like "Item Base Stats", not tied to an ability
                name = tokens.get(f"dota_tooltip_ability_{key}".lower())
                if name:
                    common[name.lower()] = [abs(float(v)) for v in values.split()]
                continue
            if slug == relic:
                continue  # the hero ability the souvenir modifies: the card shows the souvenir's name
            slug = next(s for s in [relic, *slugs] if ability.startswith(s + "_"))
            names.append(tokens[f"dota_tooltip_ability_{ability}".lower()])
            for stat, numbers in values.items():
                title = tokens.get(f"dota_tooltip_ability_{ability}_{stat}".lower(), stat.replace("_", " "))
                label = GENERIC.get(stat) or gamedata.clean_label(title.replace("\\n", " "))
                labels[label] = [abs(float(v)) for v in numbers.split()]
        for owner in slugs if slug == relic else [slug] if slug else []:
            heroes[owner].append((names, labels, "Souvenir" if slug == relic else body.get("AffixPool")))
    return heroes, common


@lru_cache(None)
def costs():
    """Item price; found by both key and screen name."""
    items = [item for item in gamedata.Catalog().items.values() if not item["recipe"]]
    return {item[by]: item["cost"] for item in items for by in ("key", "name")}


@lru_cache(None)
def table(slug):
    path = HERE / "tables" / f"{slug}.json"
    return json.loads(path.read_text(encoding="utf-8")) if slug in affixes()[0] and path.exists() else None


def slug_of(hero):
    return gamedata.hero_slug(str(hero).lower().replace(" ", "_"))


def gold_ahead(stage_round):
    """Gold to be earned after this shop until the last shop (estimate)."""
    now = round_index(stage_round)
    return EARNED * sum(rules()["pool"][now:]) + sum(gold for n, gold in SIDESHOW.items() if n >= now)


def progress(stage_round):
    """The share of the run's gold earned so far, 0-1."""
    return 1 - gold_ahead(stage_round) / gold_ahead((1, 1))


def stage_factor(stage_round):
    return STAGE[0] + (STAGE[1] - STAGE[0]) * progress(stage_round)


def number(amount):
    return split_stat(amount)[1] if isinstance(amount, str) else amount


def step_of(numbers, amount):
    """The number's place among the four tiers; None if it matches none exactly."""
    return next((i for i, n in enumerate(numbers) if n and amount is not None and abs(n - abs(amount)) < .01), None)


def worth_of(tier, share):
    """Gold of the tier: the midpoint of the list price and the number's share of the range. The effect is proportional to the number,
    while the list price counts higher tiers as pricier (sockets are limited); the truth lies between the two."""
    price = rules()["price"]
    return (price[tier] + price[3] * min(1, share)) / 2


@lru_cache(1000)
def find(hero, ability, stat, amount, tier):
    """The file's counterpart of the augment on screen -> [(abilities, labels, pool, tier)]; several on a tie."""
    rows, named = affixes()[0].get(hero, []), {}
    for name in {n for names, _, _ in rows for n in names}:
        named[name] = max(alike(part, name) for part in [ability, *re.split(r"[/,&+]", ability)])
    if not named or max(named.values()) < .8:
        return []
    wanted = {name for name, score in named.items() if score == max(named.values())}
    words, scored = translate(stat), []
    for names, labels, pool in rows:
        if not wanted & set(names):
            continue
        for label, numbers in labels.items():
            other = {stem(word) for word in re.findall(r"\w+", label.replace("dps", "damage per second"))}
            text = max(2 * len(words & other) / (len(words) + len(other)), alike(stat, label))
            level = step_of(numbers, amount) if tier is None else tier
            exact = level is not None and amount is not None and abs(numbers[level] - abs(amount)) < .01
            if level is not None and (text >= .6 or exact):
                scored.append((round(2 * text, 2) + exact, (names, labels, pool, level)))
    best = max((score for score, _ in scored), default=0)
    return [row for score, row in scored if score == best]


def augment_value(hero, ability, stat, amount, rarity, stage_round, owned=()):
    """Gold equivalent of the augment; None if the hero, ability or stat is not recognized.

    amount or rarity may be None. owned: item keys ("item_..."); used for augments that need Aghanim's Scepter
    and for item-bound ones like "Item Base Stats"."""
    slug, ability, stat, tier, owned = slug_of(hero), str(ability or ""), str(stat or ""), tier_of(rarity), owned or ()
    amount = number(amount)
    if not table(slug):
        return None
    gold = isinstance(rarity, (int, float)) and rarity > 3  # discount and inflation distort the extra fee: the number read is more reliable
    kind = closest(ability, affixes()[1], .85)
    if kind:
        exact = step_of(affixes()[1][kind], amount)
        tier = exact if tier is None or gold and exact is not None else tier
        return None if tier is None else common_value(slug, kind, tier, stage_round, owned)
    values = []
    rows = gold and find(slug, ability, stat, amount, None) or find(slug, ability, stat, amount, tier)
    for names, labels, pool, level in rows:
        ranks = [SOUVENIR * table(slug)["souvenirs"].get(names[0], 25) / 50] if pool == "Souvenir" else []
        for name in names:
            row = table(slug)["augments"].get(name)
            if row:
                liked = [fold(b) for b in row["best"]]
                ranks.append(row["value"] / 50 * max(
                    FIT[liked.index(fold(label))] if fold(label) in liked else FIT[3] for label in labels))
        shares = [numbers[level] / max(numbers) for numbers in labels.values() if max(numbers)]
        if shares and not any(shares):  # the number is zero at this tier ("+0 seviye", +0 levels): it fills the socket for nothing
            values.append(0)
        elif ranks and shares:
            use = max(ranks) + (sum(ranks) - max(ranks)) / 2  # Kez, Troll: one augment serves two abilities
            if pool == "Scepter" and not {"item_ultimate_scepter", "item_ultimate_scepter_2"} & set(owned):
                use *= .25  # useless without Scepter, maybe bought later
            values.append(worth_of(level, sum(shares) / len(shares)) * use)
    return round(stage_factor(stage_round) * sum(values) / len(values)) if values else None


@lru_cache(1)
def active_items():
    """Items with an effect on use, i.e. with a value that "Item Active Ability" boosts."""
    text = (Path(__file__).parent / "gamedata" / "npc_items_levels_override.txt").read_text(encoding="utf-8", errors="replace")
    parts = re.split(r'\n\t"(item_\w+)"', text)
    return {name for name, body in zip(parts[1::2], parts[2::2]) if "apply_active_bonus" in body}


def common_value(hero, kind, tier, stage_round, owned=()):
    """Augments not tied to an ability: they boost the item or the other augments by a percentage."""
    share = affixes()[1][kind][tier] / 100
    if kind in HOST:
        ranked = sorted(table(hero)["items"].items(), key=lambda row: -row[1]["value"])[:3]
        final = sum(costs().get(name, 5000) for name, _ in ranked) / 3
        host = max([1500, progress(stage_round) * final] + [costs().get(key, 0) for key in owned])  # 1500: the first item
        if kind == "item active ability":  # idle if there is no item to press; one to be bought later counts at half value
            keys = {item["name"]: key for key, item in gamedata.Catalog().items.items()}
            later = [costs().get(name, 0) / 2 for name, _ in ranked if keys.get(name) in active_items()
                     and progress(stage_round) < .95]  # no items are bought after the last shop
            host = max([0, *later] + [costs().get(key, 0) for key in owned if key in active_items()])
        if kind == "item base stats" and "item_greater_crit" in owned:  # damage, crit chance and multiplier grow together
            host = max(host, costs()["item_greater_crit"] * DAEDALUS / HOST[kind])
        floor = 2 * STATS_WORTH * rules()["price"][tier] if kind == STATS and round_index(stage_round) != 14 else 0
        return round(max(floor, share * HOST[kind] * host))
    if kind in OTHERS:  # the others: a "rare" augment on the hero's good abilities
        return round(share * OTHERS[kind] * 1.5 * worth_of(2, .8) * stage_factor(stage_round))
    return round(.8 * rules()["price"][tier] * stage_factor(stage_round)) if share else 0  # one extra charge


def penalty_cost(hero, stat, amount, stage_round, gold_to_spend=None, rarity=None):
    """Gold equivalent of the red penalty, positive = bad; None if not recognized.

    If amount was not read or matches none of the four tiers ("-1" instead of "-15"), it is computed from rarity; if that is missing too,
    the average tier is used: 1.575 with the file's rarity weights (1.59 over the 29 complete Eldritch cards read in the recordings).
    A positive number is not a penalty (ability tooltip): None.
    gold_to_spend: total gold to be spent on items (current + future); if not given, future gold is estimated."""
    rates, amount = (table(slug_of(hero)) or {}).get("penalties"), number(amount)
    name = closest(str(stat or ""), PENALTIES, .8)
    if not rates or not name or len(fold(str(stat))) > len(name) + 3:  # "BONUS MOVEMENT SPEED" is not a penalty
        return None
    step = rules()["penalty"][name]
    if amount is None or (amount < 0 or name == "shop item cost") and abs(amount) / step not in range(1, 5):
        tier, weight = tier_of(rarity), rules()["weight"]
        amount = -step * (sum(w * (i + 1) for i, w in enumerate(weight)) / sum(weight) if tier is None else tier + 1)
    points = abs(amount)
    if name == "shop item cost":
        gold = ITEM_SHARE * gold_ahead(stage_round) if gold_to_spend is None else gold_to_spend
        return round(points / 100 * gold)
    return round(points * rates["move speed" if name == "movement speed" else name]) if amount < 0 else None


def tool_value(hero, kind, stage_round, rarity=None, owned=(), penalties=None):
    """Gold equivalent of Augment Upgrader / Cleanser / Amplifier, Item Base Stats, Aghanim's Shard.

    penalties: penalties carried [(stat, number)], for Cleanser; None = unknown.
    Without rarity: the rarity-weighted average for Amplifier and Item Base Stats."""
    slug, kinds, owned = slug_of(hero), {**rules()["tool"], **affixes()[1]}, owned or ()
    kind = closest(str(kind or ""), list(kinds) + ["amplifier", "upgrader", "cleanser", "shard"], .85)
    kind = {"amplifier": "augment amplifier", "upgrader": "augment upgrader", "cleanser": "augment cleanser",
            "shard": "aghanims shard"}.get(kind, kind)
    if not table(slug) or not kind:
        return None
    if kind == "augment upgrader":  # a strong player always buys it after act 2: at least the 1200 on screen
        return round(kinds[kind] * stage_factor(stage_round))
    if kind == "augment cleanser":  # removes the costliest penalty; if the carried ones are unknown, the average penalty
        steps = rules()["penalty"]
        if penalties is None:
            return round(sum(penalty_cost(slug, s, None, stage_round) for s in steps) / len(steps))
        return max([penalty_cost(slug, s, n, stage_round) or 0 for s, n in penalties], default=0)
    if kind == "aghanims shard":
        row, late = table(slug)["items"]["Aghanim's Shard"], progress(stage_round)
        return 0 if "item_aghanims_shard" in owned else round(
            kinds[kind] * (late * row["value"] + (1 - late) * row["early"]) / 50)
    tiers = [tier_of(rarity)] if tier_of(rarity) is not None else [i for i in range(4) if affixes()[1][kind][i]]
    weight = rules()["weight"]
    return round(sum(weight[t] * common_value(slug, kind, t, stage_round, owned) for t in tiers)
                 / sum(weight[t] for t in tiers))
