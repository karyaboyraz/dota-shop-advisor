"""Structural check of tables/<hero>.json. Exits 1 on any problem.

    python3 tables/check.py                 names, coverage, types, ranges, one scale for all heroes
    python3 tables/check.py --raw cards.json  also recounts every "n" from the scraped winning loadouts
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import gamedata  # noqa: E402

PENALTIES = ["strength", "agility", "intelligence", "all stats", "damage", "attack speed", "health", "mana",
             "spell amplification", "armor", "move speed", "shop item cost"]
# gold per point: wider than any hero needs, narrow enough to catch a slipped digit
PENALTY_RANGE = {"strength": (30, 130), "agility": (5, 110), "intelligence": (5, 100), "all stats": (70, 200),
                 "damage": (1, 80), "attack speed": (.5, 40), "health": (1.5, 4), "mana": (.3, 3),
                 "spell amplification": (2, 200), "armor": (40, 140), "move speed": (4, 35), "shop item cost": (100, 300)}
# engine stats without their own label in the language files; the shop prints "COOLDOWN: -12%" and "LEVELS: +1"
GENERIC = {"cooldown", "mana cost", "cast range", "charge restore time", "levels", "damage"}
# dark_carnival_game_mode.vdata, m_LimitedTimeOfferItems; a hero with an upgrade entry gets the second item instead
OFFERS = """blink force_staff black_king_bar cyclone bracer null_talisman wraith_band wind_waker swift_blink
falcon_blade octarine_core solar_crest dagon_5 arcane_blink consecrated_wraps overwhelming_blink assault crimson_guard
vladmir moon_shard radiance boots_of_bearing guardian_greaves aether_lens soul_ring pipe ultimate_scepter""".split()
UPGRADES = {"blink": ("arcane_blink", "overwhelming_blink"), "force_staff": ("dc_force_boots",),
            "aether_lens": ("dc_telescope",)}
GROUPS = ("m_Items", "m_Antiques", "m_Souvenirs", "m_FlexSouvenirPool")
tokens = gamedata._tokens()


def title(key):
    found = tokens.get(f"dota_tooltip_ability_{key}".lower(), "")
    # the Pelt has no title of its own in the local files, only its recipe does
    return found or tokens.get(f"dota_tooltip_ability_{key.replace('item_', 'item_recipe_', 1)}".lower(), "").removesuffix(" Recipe")


def label(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("\\n", " ")).strip()


def load_pools():
    text = (gamedata.DATA / "item_pool.vdata").read_text(encoding="utf-8-sig")
    pools = {}
    for block in re.split(r"(?=m_sHeroName = )", text)[1:]:
        hero = gamedata.hero_slug(re.match(r'm_sHeroName = "([^"]+)"', block)[1])
        lists = dict(re.findall(r"(m_\w+)\s*=\s*\{\s*m_vecItemNames\s*=\s*\[(.*?)\]", block, re.S))
        pools[hero] = {g: re.findall(r'"(item_\w+)"', lists.get(g, "")) for g in GROUPS}
    return pools


def load_recipes():
    merged = {}  # the mode's own file overrides the base game's recipe of the same key
    for name in ("items.txt", "npc_items_custom.txt"):
        for key, body in gamedata._read(name).get("DOTAAbilities", {}).items():
            if isinstance(body, dict):
                merged.setdefault(key, {}).update(body)
    return {body["ItemResult"]: {p.strip().rstrip("*") for option in body["ItemRequirements"].values()
                                 for p in option.split(";") if p.strip() and "recipe" not in p}
            for body in merged.values() if body.get("ItemRecipe") == "1" and body.get("IsObsolete") != "1"
            and body.get("ItemResult") and isinstance(body.get("ItemRequirements"), dict)}


def load_abilities():
    """{hero: {ability name: labels of its augments}}"""
    found = {}
    for body in gamedata._read("npc_items_affixes.txt").get("DOTAAbilities", {}).values():
        for ability, values in (body.get("AbilityValues", {}) if isinstance(body, dict) else {}).items():
            if isinstance(values, dict):
                found.setdefault(ability.lower(), set()).update(
                    label(gamedata.clean_label(tokens.get(f"dota_tooltip_ability_{ability}_{v}".lower(), ""))) for v in values)
    return found


def unique(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError(f"repeated key {[k for k, n in Counter(keys).items() if n > 1]}")
    return dict(pairs)


def whole(value, low=0, high=100):
    return type(value) is int and low <= value <= high


def closure(keys, recipes):
    seen, todo = set(), list(keys)
    while todo:
        key = todo.pop()
        if key not in seen:
            seen.add(key)
            todo += recipes.get(key, ())
    return seen


def check_items(items, pool, recipes, english, wrong):
    for key in closure(pool["m_Items"] + pool["m_Antiques"], recipes):
        if not title(key):
            wrong(f"game files have no name for {key}")
        elif title(key) not in items:
            wrong(f"missing item: {title(key)}")
    for key in OFFERS:
        names = [title("item_" + k) for k in (key, *UPGRADES.get(key, ()))]
        if not any(n in items for n in names):
            wrong(f"missing limited time offer: {names[0]}")
    for name, row in items.items():
        if name not in english:
            wrong(f"unknown item name: {name}")
        if not isinstance(row, dict) or set(row) != {"value", "early", "n", "why"}:
            wrong(f"{name}: wrong fields")
            continue
        if not (whole(row["value"]) and whole(row["early"]) and whole(row["n"], 0, 10000)):
            wrong(f"{name}: value/early/n out of range {row}")
        if not isinstance(row["why"], str) or not 5 <= len(row["why"]) <= 260:
            wrong(f"{name}: why is empty or too long")
            continue
        quoted = re.search(r"(\d+)(?:/| of )(\d+) (?:wins|winning)", row["why"])
        if quoted and int(quoted[1]) != row["n"]:
            wrong(f"{name}: why says {quoted[1]} wins, n is {row['n']}")


def check_hero(hero, table, pool, recipes, abilities, english, wrong):
    if set(table) != {"hero", "role", "items", "souvenirs", "augments", "penalties"}:
        return wrong(f"top level keys {sorted(table)}")
    if table["hero"] != hero or not isinstance(table["role"], str) or len(table["role"]) < 10:
        wrong("hero or role")
    check_items(table["items"], pool, recipes, english, wrong)

    wanted = {title(k) for k in pool["m_Souvenirs"] + pool["m_FlexSouvenirPool"]}
    if wanted != set(table["souvenirs"]):
        wrong(f"souvenirs differ from the pool: {sorted(wanted ^ set(table['souvenirs']))}")
    if not all(whole(v) for v in table["souvenirs"].values()):
        wrong("souvenir value out of range")

    labels = {}
    for ability, found in abilities.items():
        if ability.startswith(hero + "_"):
            labels.setdefault(title(ability), set()).update(found)
    if set(labels) != set(table["augments"]):
        wrong(f"abilities differ from the affix file: {sorted(set(labels) ^ set(table['augments']))}")
    for name, row in table["augments"].items():
        if set(row) != {"value", "best"} or not whole(row["value"]) or not 1 <= len(row["best"]) <= 3:
            wrong(f"augment {name}: {row}")
            continue
        for best in row["best"]:
            if best != best.lower() or label(best) not in labels.get(name, set()) | GENERIC:
                wrong(f"augment {name}: no such stat: {best}")

    cost = table["penalties"]
    if list(cost) != PENALTIES:
        return wrong(f"penalty keys {list(cost)}")
    for name, (low, high) in PENALTY_RANGE.items():
        if isinstance(cost[name], bool) or not isinstance(cost[name], (int, float)) or not low <= cost[name] <= high:
            wrong(f"penalty {name} = {cost[name]}, expected {low}-{high}")
    total = cost["strength"] + cost["agility"] + cost["intelligence"]
    if not .75 * total <= cost["all stats"] <= 1.25 * total:
        wrong(f"all stats {cost['all stats']} does not fit the three attributes ({total})")

    # one scale for every hero: without this two heroes cannot share a threshold
    finals = [table["items"][title(k)]["value"] for k in pool["m_Items"] + pool["m_Antiques"] if title(k) in table["items"]]
    if not (75 <= max(finals) <= 98 and 25 <= sum(finals) / len(finals) <= 60):
        wrong(f"item values off scale: best {max(finals)}, mean {sum(finals) / len(finals):.0f}")
    if max(v["value"] for v in table["augments"].values()) != 94:
        wrong("best augmented ability must be 94")
    if not 75 <= max(table["souvenirs"].values()) <= 98:
        wrong("best souvenir off scale")


def main():
    problems, tables = [], {}
    pools, recipes, abilities = load_pools(), load_recipes(), load_abilities()
    english = {title(k[len("dota_tooltip_ability_"):]) for k in tokens if k.startswith("dota_tooltip_ability_item_")
               and not re.search(r"_(description|lore|note\d+)$", k)} | {title(k) for k in recipes} - {""}
    files = {p.stem for p in HERE.glob("*.json")}
    if files != set(pools):
        problems.append(f"files and heroes differ: {sorted(files ^ set(pools))}")
    for hero in sorted(files & set(pools)):
        try:
            tables[hero] = json.loads((HERE / f"{hero}.json").read_text(encoding="utf-8"), object_pairs_hook=unique)
            check_hero(hero, tables[hero], pools[hero], recipes, abilities, english,
                       lambda text, hero=hero: problems.append(f"{hero}: {text}"))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            problems.append(f"{hero}: cannot be read: {error!r}")
    if len({t["penalties"].get("shop item cost") for t in tables.values() if "penalties" in t}) > 1:
        problems.append("shop item cost differs between heroes")

    if "--raw" in sys.argv:
        cards = json.loads(Path(sys.argv[sys.argv.index("--raw") + 1]).read_text(encoding="utf-8"))
        names = {k: v["hero"] for k, v in json.loads((HERE.parent / "builds.json").read_text(encoding="utf-8")).items()
                 if k in tables}
        for hero, table in tables.items():
            runs = [c["items"] for c in cards if c["hero"] == names[hero] and c["diff"] >= 4]
            seen = Counter(n for items in runs for n in {"Dagon" if i.startswith("Dagon") else i for i in items})
            problems += [f"{hero}: {n}: n {row['n']}, counted {seen[n]}" for n, row in table["items"].items()
                         if row["n"] != seen[n]]
            problems += [f"{hero}: {n} is in {c}/{len(runs)} wins but not in the table" for n, c in seen.items()
                         if c >= .1 * len(runs) and n not in table["items"]]

    known = {v["name"] for v in gamedata.Catalog().items.values()}
    unseen = Counter(n for t in tables.values() for n in t["items"] if n not in known)
    if unseen:
        print("note: Catalog cannot recognise these on screen:", dict(unseen))
    for text in problems:
        print("PROBLEM", text)
    rows = sum(len(t["items"]) for t in tables.values())
    print(f"{len(tables)} tables, {rows} item rows, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
