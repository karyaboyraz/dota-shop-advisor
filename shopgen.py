"""Fast probability model of which columns appear in a new or rerolled shop.

Weights are read from dark_carnival_game_mode.vdata. What the file does not say (the candidate set, how the multipliers
are applied) was chosen from recorded shops; comparison table: python3 test_shopgen.py

What the recordings show:
- A candidate is EVERY step toward an item in the hero's pool whose missing parts are only plain components/recipes. If a
  missing part is a combined item, that intermediate item becomes a column first (Sange or Yasha, not Sange and Yasha).
- The "can't afford" multiplier looks at the cheapest missing component, not at the column total.
- An unpinned column of the last seen shop never repeated in the very next one; it can return two shops later.
- m_nShopMaxItemCost (1000, 2000, 3000 ...) does not cap the column price.

round_no: the round the shop calls "SIRADAKİ" (up next); 1-1 = 1 ... 1-final = 4, sideshow = 5, 2-1 = 6 ... final = 14.
"""
import random
import re
from collections import Counter
from functools import lru_cache

from gamedata import DATA, hero_slug, parse_kv

SLOTS = 4        # 3 in the file; the fourth is the player's permanent upgrade (blessing_shop_item_slot). From the screen: layout.py
OFFER_SLOTS = 2  # limited time offer: 1 in the file, the second is blessing_limited_time_offer_slot
SHARD = "item_aghanims_shard"
UPGRADER, CLEANSER = "item_dark_carnival_socket_tool_upgrade", "item_dark_carnival_socket_tool_cleanse"
BOOTS = {"item_phase_boots", "item_arcane_boots", "item_power_treads"}
BOOTS_AGAIN = .1  # not in the file: with boots owned, another boots path never appeared (~4 columns expected)
# Items from the neutral pool have no IsAntique flag in the file, but the shop shows Vampire Fangs with a purple antique header
# (recording 233257). If not counted as antique, 6.2 columns are expected, 1 appeared.
NEUTRAL = {"item_vampire_fangs", "item_broom_handle"}

# The three recipes of these items are for strength / intelligence / agility in order; the shop shows the hero's own.
BY_ATTRIBUTE = {"item_power_treads", "item_dc_vambrace", "item_dc_apex"}
ATTRIBUTE = {hero: i for i, names in enumerate((
    "axe dawnbreaker kunkka legion_commander mars spirit_breaker",
    "crystal_maiden invoker keeper_of_the_light lina muerta oracle",
    "gyrocopter hoodwink kez sniper troll_warlord ursa")) for hero in names.split()}  # the rest: unknown


@lru_cache(None)
def rules():
    """(numbers, antique items, limited time offer list)"""
    text = (DATA / "dark_carnival_game_mode.vdata").read_text(encoding="utf-8-sig")
    numbers = {k: float(v) for k, v in re.findall(r"^\t\t(m_\w+) = (-?[\d.]+)\s*$", text, re.M)}
    numbers.update((k, float(v)) for k, v in re.findall(r"EDarkCarnivalLimitedTimeSlotType_(\w+) = (\d+)", text))
    offers = re.search(r"m_LimitedTimeOfferItems = .*?\[(.*?)\]", text, re.S)[1]
    custom = parse_kv((DATA / "npc_items_custom.txt").read_text(encoding="utf-8-sig", errors="replace"))
    antiques = {k for k, body in custom["DOTAAbilities"].items() if isinstance(body, dict) and body.get("IsAntique") == "1"}
    return numbers, antiques | NEUTRAL, re.findall(r'"(item_\w+)"', offers)


def recipes(catalog, hero, key):
    """Recipes the hero can see."""
    options = catalog.items[key]["options"]
    mine = ATTRIBUTE.get(hero_slug(hero))
    return [options[mine]] if key in BY_ATTRIBUTE and mine is not None else options


def lacking(catalog, hero, key, owned):
    """(owned, missing) direct components; with several recipes, the one that is cheapest to finish."""
    results = []
    for option in recipes(catalog, hero, key):
        pool, have, need = Counter(owned), [], []
        for part in option or [key]:
            (have if pool[part] > 0 else need).append(part)
            pool[part] -= 1
        results.append((sum(catalog.items[p]["cost"] for p in need if p in catalog.items), len(results), have, need))
    return min(results)[2:]


def steps(catalog, hero, owned):
    """{composite item: share}: paths to pool items not yet bought. If it is not known which recipe
    will be shown, the share is split among the recipes."""
    found, owned = {}, Counter(owned)
    todo = [(k, 1, 1) for k in catalog.pools.get(hero_slug(hero), [])]
    while todo:
        key, share, count = todo.pop()  # count: Vambrace needs two Bracers; with one owned, the second is still on the path
        item = catalog.items.get(key)
        if not item or owned[key] >= count or not (item["parts"] or key == SHARD) or found.get(key, 0) >= share:
            continue
        found[key] = share
        options = recipes(catalog, hero, key)
        options = options if key in BY_ATTRIBUTE else options[:1]
        counts = Counter(p for option in options for p in dict.fromkeys(option))
        todo += [(p, share * n / len(options), max(option.count(p) for option in options)) for p, n in counts.items()]
    return found


def blocked(catalog, need):
    """If a missing component is a combined item, that intermediate item first appears in its own column."""
    return any(p not in catalog.items or catalog.items[p]["parts"] for p in need)


def column_only(key):
    """Those marked ExcludeInCraftables in the file (all antiques, not NEUTRAL) cannot enter the combine row."""
    return key in rules()[1] - NEUTRAL


def candidates(catalog, hero, owned, gold, round_no, seen=(), skipped=(), reroll=False):
    """{item: weight}. seen: the unbought columns of the PREVIOUS shop (not older ones);
    skipped: those among them for which the gold covers a component. round_no does not change the result (see top)."""
    number, antiques, _ = rules()
    owned, gold, weights = list(owned), gold or 0, {}
    for key, weight in steps(catalog, hero, owned).items():
        have, need = lacking(catalog, hero, key, owned)
        if blocked(catalog, need):
            continue
        cost, antique = catalog.items[key]["cost"], key in antiques
        solid = [catalog.items[p]["cost"] for p in need if p in catalog.items and not catalog.items[p]["recipe"]]
        if not solid:  # only the recipe is missing: on the "Craftable from inventory" row
            weight *= number["m_flExcludedInCraftablesCompletableRecipeWeightMultiplier" if column_only(key)
                             else "m_flCompletableRecipeWeightMultiplier"]
        elif min(solid) > gold:
            weight *= number["m_flNotAffordableRerollWeightMultiplier" if reroll else "m_flNotAffordableWeightMultiplier"]
        if have:  # 12x, scaled by the owned share of the item; 3-4x regardless of the share fits the recordings equally well
            boost = number["m_flShopUpgradeItemWeightMultiplier"]
            if antique:
                boost *= number["m_flAntiqueUpgradeItemWeightEffectiveness"]
            share = sum(catalog.items[p]["cost"] for p in have if p in catalog.items) / cost
            weight *= 1 + (boost - 1) * share
            if solid and (1 - share) * 100 < number["m_flLowCostThresholdPercentage"]:
                weight *= number["m_flLowCostUpgradedItemWeightMultiplier"]
        if antique:
            weight *= number["m_flAntiqueWeightMultiplier"]
        if key in BOOTS and BOOTS & set(owned):
            weight *= BOOTS_AGAIN
        if key in seen:
            weight *= number["m_flAlreadySeenNotBoughtWeightMultiplier"]
        if key in skipped:
            weight *= number["m_flSkippedAffordableItemsWeightMultiplier"]
        if weight > 0:
            weights[key] = weight
    return weights


def affordable(catalog, hero, owned, gold, shop):
    """Columns of the previous shop for which the gold covers at least one component: passed to candidates() as skipped."""
    found = []
    for key in (k for k in shop if k in catalog.items):
        costs = [catalog.items[p]["cost"] for p in lacking(catalog, hero, key, owned)[1]
                 if p in catalog.items and not catalog.items[p]["recipe"]]
        if costs and min(costs) <= (gold or 0):
            found.append(key)
    return found


def draw(weights, kept, n, rng, slots):
    """Pinned ones + weighted draw without replacement (exponential clocks: the first to ring are chosen)."""
    pairs, free = [(w, k) for k, w in weights.items() if k not in kept], max(0, slots - len(kept))
    return [kept + [k for _, k in sorted([(rng.expovariate(w), k) for w, k in pairs])[:free]] for _ in range(n)]


def sample(catalog, hero, owned, gold, round_no, seen=(), skipped=(), reroll=False,
           n=300, rng=random, pinned=(), slots=None):
    """n possible shops, each a list of item keys; pinned columns first. For the single item that replaces
    a finished column: pinned = the other three columns. In the same shop a neighboring column left with only its recipe stays
    in place (recording 231244) but drops out of pinned: reduce slots by one for each."""
    weights = candidates(catalog, hero, owned, gold, round_no, seen, skipped, reroll)
    return draw(weights, still_pinned(catalog, hero, owned, pinned), n, rng, slots or SLOTS)


def still_pinned(catalog, hero, owned, pinned):
    """A pinned column that was bought or has only its recipe left drops out (moves to the combine row)."""
    return [k for k in dict.fromkeys(pinned) if k not in owned and (column_only(k) or k not in catalog.items or any(
        p not in catalog.items or not catalog.items[p]["recipe"] for p in lacking(catalog, hero, k, owned)[1]))]


def chance(catalog, hero, owned, gold, round_no, seen=(), skipped=(), reroll=False, pinned=(), n=3000, slots=None):
    """{item: probability of appearing in the next shop}, high to low; the same input always gives the same result."""
    shops = sample(catalog, hero, owned, gold, round_no, seen, skipped, reroll, n, random.Random(1), pinned, slots)
    return {k: count / n for k, count in Counter(k for shop in shops for k in shop).most_common()}


def limited(catalog, owned, gold, round_no, slots=OFFER_SLOTS):
    """{key: probability of appearing in one of the two limited time offer cards}; "souvenir" is any souvenir.
    A common list independent of the hero; reroll does not change these cards, they refresh every round."""
    number, _, offers = rules()
    price = 1 - number["m_flLimitedTimeOfferPriceDiscount"] / 100
    limit = (gold or 0) * number["m_flLimitedTimeOfferMaxCostPercentOfGold"] / 100
    # the shop uses the counter of the round that has just ended: a 1125 Falcon Blade appeared before 1-final (single recording)
    floor = number["m_nLimitedTimeOfferLateRoundMinItemCost"] if (round_no or 0) > number["m_nLimitedTimeOfferLateRoundStart"] else 0
    fits = [k for k in offers if k in catalog.items and k not in owned
            and catalog.items[k]["cost"] >= floor and catalog.items[k]["cost"] * price <= limit]
    weights = {k: number["Item"] / len(fits) for k in fits}
    weights.update({"souvenir": number["Souvenir"], UPGRADER: number["AugmentUpgrader"], CLEANSER: number["AugmentCleanser"]})
    if SHARD not in owned and catalog.items[SHARD]["cost"] * price <= limit:
        weights[SHARD] = number["Shard"]
    chances = dict.fromkeys(weights, 0)

    def walk(left, p, depth):
        total = sum(left.values())
        for key, weight in left.items():
            chances[key] += p * weight / total
            if depth > 1:
                walk({k: w for k, w in left.items() if k != key}, p * weight / total, depth - 1)
    walk(weights, 1, slots)
    return chances
