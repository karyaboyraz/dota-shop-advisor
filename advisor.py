"""Ranking of items / components / augments by hero and gold. Pure Python, testable anywhere."""
import json
from collections import Counter
from pathlib import Path

from gamedata import hero_slug

PROFILES = json.loads((Path(__file__).parent / "heroes.json").read_text(encoding="utf-8"))

# Approximate gold value of one unit of a stat (from the base components' prices).
GOLD = {
    "bonus_strength": 55, "bonus_agility": 55, "bonus_intellect": 55, "bonus_all_stats": 165,
    "bonus_damage": 55, "bonus_attack_speed": 25, "bonus_health": 4, "bonus_mana": 3,
    "bonus_armor": 90, "bonus_health_regen": 80, "bonus_mana_regen": 130, "bonus_hp_regen": 80,
    "spell_amp": 200, "bonus_spell_amp": 200, "cast_range_bonus": 4, "bonus_movement_speed": 9,
    "bonus_magical_armor": 30, "magic_resistance": 30, "status_resistance": 40,
    "bonus_evasion": 50, "lifesteal_percent": 60, "spell_lifesteal": 70, "bonus_cooldown": 90,
    "manacost_reduction": 60, "cast_speed_pct": 30, "movement_speed_percent_bonus": 60,
}

WEIGHTS = {
    "attack": {"bonus_damage": 1.5, "bonus_attack_speed": 1.4, "bonus_agility": 1.2,
               "lifesteal_percent": 1.2, "bonus_strength": .8, "bonus_health": .8,
               "spell_amp": .1, "bonus_spell_amp": .1, "bonus_intellect": .2,
               "manacost_reduction": .1, "cast_speed_pct": .1, "bonus_mana_regen": .2,
               "cast_range_bonus": .1, "bonus_mana": .3},
    "spell": {"spell_amp": 1.6, "bonus_spell_amp": 1.6, "bonus_intellect": 1.3,
              "bonus_mana": 1.1, "bonus_mana_regen": 1.3, "manacost_reduction": 1.3,
              "bonus_cooldown": 1.5, "cast_speed_pct": 1.2, "spell_lifesteal": 1.2,
              "bonus_damage": .2, "bonus_attack_speed": .2, "bonus_agility": .4},
    "tank": {"bonus_health": 1.5, "bonus_strength": 1.4, "bonus_armor": 1.3,
             "bonus_health_regen": 1.3, "bonus_hp_regen": 1.3, "bonus_magical_armor": 1.2,
             "magic_resistance": 1.2, "status_resistance": 1.2, "bonus_damage": .6,
             "spell_amp": .5, "bonus_attack_speed": .5},
    "support": {"bonus_mana_regen": 1.4, "cast_range_bonus": 1.4, "bonus_health": 1.2,
                "bonus_intellect": 1.1, "bonus_cooldown": 1.4, "bonus_armor": 1,
                "bonus_damage": .2, "bonus_attack_speed": .3},
}


def profile_of(hero):
    return PROFILES.get(hero_slug(hero), "attack")


def worth(item, profile):
    """Gold value of the item for the hero. For an item with no stats of its own (sum of components), the components count."""
    weights = WEIGHTS[profile]
    return sum(GOLD[s] * v * weights.get(s, .25) for s, v in item["stats"].items() if s in GOLD and v > 0)


def score(item, profile):
    return worth(item, profile) / item["cost"]


def missing_parts(catalog, key, owned, visible=()):
    """Components to buy after subtracting what is owned, and the remaining cost; the recipe that finishes cheapest is chosen."""
    results = []
    for number, option in enumerate(catalog.items[key]["options"]):
        need = _missing(catalog, key, option, owned)
        left = sum(catalog.items[k]["cost"] for k in need)
        unseen = sum(1 for k in need if visible and k not in visible and not catalog.items[k]["recipe"])
        results.append((unseen, left, number, need))
    _, left, _, need = min(results)
    return need, left


def _missing(catalog, key, option, owned):
    pool = Counter(owned)  # a component inside a combined item can no longer be used on its own

    def walk(k):
        if pool[k]:
            pool[k] -= 1
            return []
        item = catalog.items.get(k)
        if not item:
            return []
        return [leaf for part in item["parts"] for leaf in walk(part)] if item["parts"] else [k]

    return [leaf for part in option for leaf in walk(part)] if option else [key]


def slots_left(catalog, owned):
    """Main slots for shop items: an NPC's item (Unwavering Condition, Fragile Egg) sits in one of the six and stays there
    (17 Dec: with it six full slots were counted as five and no sale was advised)."""
    return 6 - sum(k not in catalog.items and k.startswith("item_dark_carnival") for k in owned)


def after(catalog, key, owned):
    """What is left once key is completed: spent components drop, the item is added."""
    option = min(catalog.items[key]["options"],
                 key=lambda o: sum(catalog.items[k]["cost"] for k in _missing(catalog, key, o, owned)))
    pool = Counter(owned)

    def eat(k):
        if pool[k]:
            pool[k] -= 1
        else:
            for part in catalog.items.get(k, {"parts": ()})["parts"]:
                eat(part)
    for part in option:
        eat(part)
    return list(pool.elements()) + [key]


def part_name(catalog, key):
    item = catalog.items[key]
    return "Recipe" if item["recipe"] else item["name"]


def buy_now(catalog, need, gold):
    """Components that fit the gold, most expensive first."""
    chosen = []
    for key in sorted(need, key=lambda k: -catalog.items[k]["cost"]):
        if catalog.items[key]["cost"] <= gold:
            chosen.append(key)
            gold -= catalog.items[key]["cost"]
    return chosen


def rank_items(catalog, keys, hero, gold, owned=()):
    profile = profile_of(hero)
    rows = []
    for key in dict.fromkeys(keys):
        item = catalog.items.get(key)
        if not item or item["recipe"]:
            continue
        need, left = missing_parts(catalog, key, owned)
        rows.append({
            "key": key, "name": item["name"], "cost": left, "score": score(item, profile),
            "affordable": gold is not None and left <= gold,
            "buy": [part_name(catalog, k) for k in buy_now(catalog, need, gold or 0)] if need != [key] else [],
        })
    return sorted(rows, key=lambda r: -r["score"])


def suggest_targets(catalog, hero, gold, owned=(), limit=4):
    """When the screen cannot be read: strong, reachable targets from the hero's shop pool."""
    pool = catalog.pools.get(hero_slug(hero)) or list(catalog.items)
    keys = [k for k in pool if k in catalog.items and k not in owned and k != "item_rapier"
            and not catalog.items[k]["recipe"]
            and 1000 <= catalog.items[k]["cost"] <= max((gold or 2000) * 2.5, 2500)]
    profile = profile_of(hero)
    keys.sort(key=lambda k: -worth(catalog.items[k], profile) * score(catalog.items[k], profile))
    return rank_items(catalog, keys[:limit], hero, gold, owned)


def plan_frames(rows, offered, augments, pad=10):
    """Frames to draw on screen: [(x, y, w, h, kind)].

    best: the best item the gold covers · ok: the other affordable ones ·
    part: only a component is affordable for now · no: not affordable · augment: an augment for this hero.
    """
    best = next((r["key"] for r in rows if r["affordable"]), None)
    kinds = {r["key"]: "best" if r["key"] == best else "ok" if r["affordable"]
             else "part" if r["buy"] else "no" for r in rows}
    marks = [(line, kinds[key]) for key, line in offered if key in kinds]
    marks += [(line, "augment") for _, line in augments]
    return [(line[1] - pad, line[2] - pad, line[3] + 2 * pad, line[4] + 2 * pad, kind)
            for line, kind in marks]


def hero_augments(catalog, hero):
    slug = hero_slug(hero)
    return [a for a in catalog.augments
            if not a["eldritch"] and (a["ability"].startswith(slug + "_") or a["pool"] == "Item")]
