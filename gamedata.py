"""Catalog of items, augments and components from the game's own files."""
import os
import re
from pathlib import Path

DATA = Path(os.environ.get("DSA_DATA") or Path(__file__).parent / "gamedata")  # patches.py tries the new files in a separate folder
_TOKEN = re.compile(r'//[^\n]*|"((?:[^"\\]|\\.)*)"|([{}])')


def parse_kv(text):
    stack, key = [{}], None
    for match in _TOKEN.finditer(text):
        string, brace = match.group(1), match.group(2)
        if brace == "{":
            child = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif brace == "}":
            stack.pop()
        elif string is None:
            continue
        elif key is None:
            key = string
        else:
            stack[-1][key] = string
            key = None
    return stack[0]


def _read(name):
    return parse_kv((DATA / name).read_text(encoding="utf-8-sig", errors="replace"))


def _tokens():
    """Localization keys are lowercased: the file mixes Ability/ability."""
    found = {}
    for name in ("abilities_english.txt", "addon_english.txt"):
        text = (DATA / name).read_text(encoding="utf-8-sig", errors="replace")
        for key, value in re.findall(r'^\s*"([^"]+)"\s+"((?:[^"\\]|\\.)*)"', text, re.M):
            found[re.sub(r":\w$", "", key.lower())] = value  # "item_chasm_stone:n" = inflected name
    return found


def _number(value):
    if isinstance(value, dict):
        value = value.get("value", "")
    try:
        return float(str(value).split()[0].rstrip("%"))
    except (ValueError, IndexError):
        return None


class Catalog:
    def __init__(self):
        tokens = _tokens()
        self.pools = load_pools()
        raw = {}
        for name in ("items.txt", "npc_items_custom.txt"):
            for key, body in _read(name).get("DOTAAbilities", {}).items():
                if isinstance(body, dict):
                    raw.setdefault(key, {}).update(body)
        for key, body in _read("npc_items_levels_override.txt").get("DOTAAbilities", {}).items():
            if isinstance(body, dict) and key in raw:
                merged = dict(raw[key].get("AbilityValues", {}))
                # most entries are only an "apply_stat_bonus" flag; it must not overwrite the real stat
                merged.update({k: v for k, v in body.get("AbilityValues", {}).items()
                               if _number(v) is not None})
                raw[key]["AbilityValues"] = merged

        def title(key):
            """Pelt of the Old Wolf has no name of its own in the file, only its recipe's."""
            recipe = key.replace("item_", "item_recipe_", 1)
            return tokens.get(f"dota_tooltip_ability_{key}".lower()) or \
                tokens.get(f"dota_tooltip_ability_{recipe}".lower(), "").removesuffix(" Recipe")

        recipes, retired = {}, {}
        for key, body in raw.items():
            if body.get("ItemRecipe") == "1":
                options = body.get("ItemRequirements", {})
                if body.get("ItemResult") and options:
                    cost = int(_number(body.get("ItemCost")) or 0)
                    (retired if body.get("IsObsolete") == "1" else recipes)[body["ItemResult"]] = [
                        [p.strip().rstrip("*") for p in options[o].split(";") if p.strip()]
                        + ([key] if cost else []) for o in sorted(options)]
        # Necronomicon looks "removed" in the file, but in this mode it is sold as a component of Book of the Dead (17 heroes)
        needed, todo = set(), [key for pool in self.pools.values() for key in pool]
        while todo:
            key = todo.pop()
            if key not in needed:
                needed.add(key)
                if key not in recipes and key in retired and raw[key].get("IsObsolete") == "1":  # not Buckler's old recipe
                    recipes[key] = retired[key]
                todo += [p for option in recipes.get(key, []) for p in option]

        self.items = {}
        for key, body in raw.items():
            cost = int(_number(body.get("ItemCost")) or 0)
            is_recipe = body.get("ItemRecipe") == "1"
            crafted = key in recipes and cost <= 0  # a neutral item is sold with a recipe in this mode (Vampire Fangs)
            if crafted:
                cost = sum(int(_number(raw.get(p, {}).get("ItemCost")) or 0) for p in recipes[key][0])
            if (cost <= 0 or cost >= 90000 or key not in needed and (body.get("IsObsolete") == "1" or body.get(
                    "ItemPurchasable") == "0" and not crafted) or (not is_recipe and not title(key))):
                continue
            stats = {}
            for stat, value in body.get("AbilityValues", {}).items():
                number = _number(value)
                if number:
                    stats[stat] = number
            self.items[key] = {
                "key": key, "name": title(key) or "Recipe", "cost": cost,
                "stats": stats, "parts": recipes.get(key, [[]])[0],
                "options": recipes.get(key, [[]]), "recipe": is_recipe,
            }

        self.abilities = {}
        for key, value in tokens.items():
            if key.startswith("dota_tooltip_ability_"):
                self.abilities[key[len("dota_tooltip_ability_"):]] = value

        self.souvenirs = sorted({value for key, value in tokens.items()
                                  if key.startswith("dota_tooltip_ability_item_dark_carnival_relic_")
                                  and "<" not in value and "%" not in value
                                  and 7 < len(value) < 40 and not key.endswith(("_description", "_lore"))
                                  and not value.endswith(":")})

        self.augments = []
        for name in ("npc_items_affixes.txt", "npc_items_souvenir_affixes.txt"):
            for key, body in _read(name).get("DOTAAbilities", {}).items():
                if not isinstance(body, dict) or "BaseClass" not in body:
                    continue
                for ability, values in body.get("AbilityValues", {}).items():
                    if not isinstance(values, dict):
                        continue
                    labels = [tokens.get(f"dota_tooltip_ability_{ability}_{v}".lower(), "") for v in values]
                    self.augments.append({
                        "key": key, "ability": ability,
                        "name": self.abilities.get(ability.lower(), ""),
                        "labels": [clean_label(x) for x in labels if x],
                        "values": {k: v for k, v in values.items()},
                        "pool": body.get("AffixPool", ""),
                        "eldritch": "eldritch" in key,
                    })
                    break


def load_pools():
    """Shop pool per hero (item + antique): {slug: [item_key]}."""
    text = (DATA / "item_pool.vdata").read_text(encoding="utf-8-sig")
    pools = {}
    for block in re.split(r"^\t(?=\w+ = *$)", text, flags=re.M)[1:]:
        hero = re.search(r'm_sHeroName = "([^"]+)"', block)
        if hero:
            names = [n for group in re.findall(r"m_vecItemNames\s*=\s*\[(.*?)\]", block, re.S)
                     for n in re.findall(r'"(item_\w+)"', group)]
            pools[hero_slug(hero.group(1))] = list(dict.fromkeys(names))
    return pools


def clean_label(label):
    return re.sub(r"<[^>]+>|[%:+$]", " ", label).strip().lower()


def hero_slug(unit_name):
    return unit_name.replace("npc_dota_hero_", "").removesuffix("_dc")
