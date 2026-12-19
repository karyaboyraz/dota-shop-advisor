"""Is a reroll (free or paid) better than saving gold: average gain over the shops shopgen produces.

Question: my gold is useless in this shop. If I reroll now, is the chance of finding something I will use from this round on
worth more than the reroll's cost and waiting for the next shop (which rerolls for free anyway)?

Unit: item power (in gold) x weight of the remaining rounds.
From the file/recordings: price formula, income, probabilities. JUDGMENT: the equal split in SHARE, PATH, MARGIN.
RICH was measured: in the simulator the yield of the best purchase per shop averages 1.06-1.25 (Muerta, Dawnbreaker).
"""
import random

import economy
import shopgen
from advisor import after, missing_parts, slots_left

# Measured (20-hero table): 55% of runs are lost at the final, 13% at the two bosses. Early power also brings gold and lives,
# so 40% was split equally among the rounds (JUDGMENT).
SHARE = {1: .03, 2: .03, 3: .05, 4: .08, 6: .04, 7: .06, 8: .05, 9: .09, 11: .04, 12: .05, 13: .05, 14: .43}
RICH = 1.2
PATH = .8     # an intermediate item carries this fraction of the value of the finished item it leads to
MARGIN = 15
EARLY = {1: 4, 2: 2, 3: 1}  # MARGIN multiplier, by act
# Value of keeping the free reroll, as a share of the next paid price. Few shops remain in act 3, so it goes to waste (17 Dec:
# left unused in both matches; the reroll made once it was asked about brought Ristul's Devotion). Small difference in the simulator.
LATER = {1: 1, 2: .5, 3: 0}
SAMPLES = 300
FITTED = 250  # JUDGMENT: augment value an owned item carries per socket (average augment 485, not every socket is filled)
# Chance of a plain 500 augment appearing in a rerolled shop (weight 60/100 in the file) and the average value over 31 heroes
SCROLL = 500
SCROLL_GAIN = .6 * 485


def ahead(round_no):
    """Total weight of the rounds after the shop of round_no."""
    return sum(share for n, share in SHARE.items() if n >= round_no)


def keep(round_no):
    """What carrying 1 gold to the next shop is worth; zero at the last shop."""
    after = next((n for n in economy.SHOPS if n > round_no), None)
    return RICH * ahead(after) if after else 0


def power(catalog, rows, key, act, seen=()):
    """The item's power in that act, in gold."""
    item = catalog.items[key]
    row = rows.get(item["name"])
    if not row:
        return .5 * item["cost"]
    late = {1: .25, 2: .6, 3: 1}[act]
    best = max([PATH * rows[v["name"]]["value"] for v in catalog.items.values()
                if key in v["parts"] and v["name"] in rows], default=0)
    return item["cost"] * (.5 + .012 * (late * max(row["value"], best) + (1 - late) * row["early"]))


def net(catalog, rows, key, owned, round_no, inflation=1):
    """(price, gain): how much better finishing the item now is than carrying the same gold to the next shop."""
    price = missing_parts(catalog, key, owned)[1] * inflation
    used = [p for p in catalog.items[key]["parts"] if p in owned]
    gain = sum(share * (power(catalog, rows, key, economy.act_of(n)) - sum(
        power(catalog, rows, p, economy.act_of(n)) for p in used)) for n, share in SHARE.items() if n >= round_no)
    return price, gain - price * keep(round_no)


def value(catalog, rows, hero, owned, gold, round_no, columns, pinned, reserved, price, free, paid, inflation=1):
    """Expected gain of a reroll, net of its cost. Reroll if > MARGIN.

    reserved: gold set aside for the pinned/selected target; the caller passes 0 if the next income covers it.
    """
    cost = 0 if free else price
    budget = gold - cost - reserved
    if cost > gold or budget <= 0:
        return -1.0
    loose = [k for k in columns if k not in pinned and k not in owned]
    skipped = shopgen.affordable(catalog, hero, owned, gold, loose)
    shops = shopgen.sample(catalog, hero, owned, gold - cost, round_no, seen=loose, skipped=skipped, reroll=True,
                           n=SAMPLES, rng=random.Random(gold * 31 + round_no), pinned=[k for k in pinned if k not in owned])
    known = {}

    def best(shop):
        top = 0
        for key in shop:
            if key in pinned:
                continue
            if key not in known:
                known[key] = net(catalog, rows, key, owned, round_no, inflation)
            if known[key][0] <= budget:
                top = max(top, known[key][1])
        return top
    found = sum(best(shop) for shop in shops) / len(shops)
    # once the free reroll is used the next one is paid; a paid one also makes the following ones more expensive
    later = LATER[economy.act_of(round_no)] * economy.reroll_price(round_no, paid) if free else 20 + 10 * paid
    return found - cost * keep(round_no) - later * keep(round_no)


def last_net(catalog, rows, key, owned, inflation=1.03):
    """(price, net power): finishing the item at the last shop. Only the best six items count: if the slots are full, the new one
    replaces the weakest and its augments go too; a leftover component in the bag displaces nothing."""
    def basics(k):  # number of sockets = base components
        parts = [p for p in catalog.items[k]["parts"] if p in catalog.items and not catalog.items[p]["recipe"]]
        return sum(basics(p) for p in parts) if parts else 1

    def best(items):
        return sum(sorted(items.values(), reverse=True)[:space]) if len(items) > space else sum(items.values())
    space = slots_left(catalog, owned)
    have = [k for k in owned if k in catalog.items and k != shopgen.SHARD]  # Shard takes no slot
    now = {n: power(catalog, rows, k, 3) + FITTED * basics(k) for n, k in enumerate(have)}
    rest = [k for k in after(catalog, key, have) if k != key]
    used = list(have)
    for k in rest:
        used.remove(k)
    then = {n: power(catalog, rows, k, 3) + FITTED * basics(k) for n, k in enumerate(rest)}
    then["yeni"] = power(catalog, rows, key, 3) + FITTED * sum(map(basics, used))
    price = missing_parts(catalog, key, owned)[1] * inflation
    total = best(then)
    # Yasha next to Sange becomes Sange and Yasha for free: one slot, the augments of both stay
    bag = after(catalog, key, have)
    for k, item in catalog.items.items():
        if key in item["parts"] and not item["recipe"] and k not in have and missing_parts(catalog, k, bag)[1] == 0:
            left = [p for p in after(catalog, k, bag) if p != k]
            used = list(have)
            for p in left:
                if p in used:
                    used.remove(p)
            merged = {n: power(catalog, rows, p, 3) + FITTED * basics(p) for n, p in enumerate(left)}
            merged["yeni"] = power(catalog, rows, k, 3) + FITTED * sum(map(basics, used))
            total = max(total, best(merged))
    return price, SHARE[economy.LAST] * (total - best(now))


def swap(catalog, rows, hero, owned, gold, columns, held, price, sockets=True, offer=None, kept=False):
    """Last shop: expected extra gain if the selected ones (held) are pinned and rerolled. The leftover gold will go to waste anyway,
    and the pinned ones stay put, so rerolling at worst leaves the same purchase. If the remaining gold covers an
    augment, the chance of one appearing is counted too (17 Dec: 1,102 gold was left unspent).

    offer: (price, value) of the augment on the right; can be bought if we do not reroll. kept: if it is pinned and saved past the reroll,
    no new one appears, that one stays."""
    last, known = economy.LAST, {}

    def worth(key):
        if key not in known:
            known[key] = last_net(catalog, rows, key, owned)
        return known[key]

    def fill(money, keys, scroll=0, cost=SCROLL):
        """Best set that fits the money; scroll: expected power of the augment that the leftover can buy (cost)."""
        best = 0
        for mask in range(1 << len(keys)):
            chosen = [worth(k) for i, k in enumerate(keys) if mask >> i & 1]
            spent = sum(c[0] for c in chosen)
            if spent <= money:
                best = max(best, sum(c[1] for c in chosen) + scroll * (money - spent >= cost))
        return best
    if price > gold:
        return -1.0
    cost, scroll = offer or (SCROLL, 0)
    scroll *= SHARE[last]
    now, loose = fill(gold, held, scroll, cost), [k for k in columns if k not in held and k not in owned]
    shops = shopgen.sample(catalog, hero, owned, gold - price, last, seen=loose,
                           skipped=shopgen.affordable(catalog, hero, owned, gold, loose), reroll=True,
                           n=SAMPLES, rng=random.Random(gold * 31 + last), pinned=held)
    if not kept:  # without a free socket to put it in, no augment is looked for
        cost, scroll = SCROLL, SHARE[last] * SCROLL_GAIN * bool(sockets)
    return sum(fill(gold - price, held + [k for k in shop if k not in held], scroll, cost) for shop in shops) / len(shops) - now
