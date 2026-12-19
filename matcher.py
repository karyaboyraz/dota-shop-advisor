"""Matches OCR lines to catalog items and augments."""
import re
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache

from advisor import hero_augments, missing_parts
from gamedata import hero_slug


CENTERS = (471, 874, 1278, 1681)  # 2560x1440, 4 columns
COLUMN_CENTERS = list(CENTERS)  # this player's; layout.py changes it by column count (with 3 columns the first is missing)


def norm(text):
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def tidy(text):
    """Thousands separator mangled by OCR: "2,ooo" = 2,000; "1 ,400" = 1,400; "el,582" and "v I , 120" = 1,582 and 1,120."""
    text = re.sub(r"(\d\s?[.,])\s?[oO0]{3}", r"\g<1>000", text)
    text = re.sub(r"(?<![A-Za-z])e?[Il]\s?[.,]\s?(?=\d{3}(?!\d))", "1,", text)
    return re.sub(r"(?<!\d)(\d{1,2})\s?([.,])\s?(?=\d{3}(?!\d))", r"\1\2", text)


def likely_keys(catalog, hero):
    keys, todo = set(), list(catalog.pools.get(hero_slug(hero), []))
    while todo:
        key = todo.pop()
        if key not in keys and key in catalog.items:
            keys.add(key)
            todo += catalog.items[key]["parts"]
    return keys


@lru_cache(maxsize=2)
def name_keys(catalog):
    """{plain name: key}. Dagon and Necronomicon tiers share a name; the first one wins: the 3,010 Dagon column was taken for the
    7,400 fifth tier and looked 59% discounted."""
    return {norm(v["name"]): k for k, v in catalog.items.items()
            if not v["recipe"] and not re.fullmatch(r"item_(dagon|necronomicon)_\d", k) or k == "item_necronomicon_4"}


@lru_cache(maxsize=8192)
def closest(names, text, need):
    """The name in names most similar to text; None if the similarity is below need. The same text comes back every frame."""
    match, best, top = SequenceMatcher(None, "", text), None, 0
    for name in names:
        match.set_seq1(name)
        if min(match.real_quick_ratio(), match.quick_ratio()) >= max(need, top) and (score := match.ratio()) >= need and score > top:
            best, top = name, score
    return best


def find_items(catalog, lines, hero=""):
    """lines: [(text, x, y, w, h)] -> [(item_key, line)]"""
    names = name_keys(catalog)
    likely = likely_keys(catalog, hero)
    # Fuzzy guesses only within the hero's pool and components; an exact name is valid everywhere.
    fuzzy = tuple(n for n, k in names.items() if not likely or k in likely)
    # The column's components are known: a half-read name ("HAMMER") is completed from them.
    parts = [(title[1] + title[3] / 2, title[2], {norm(catalog.items[k]["name"]): k
              for k in closure(catalog, [key]) if k != key and not catalog.items[k]["recipe"]})
             for key, title, _ in columns(catalog, lines)]
    found = []
    for line in lines:
        text = norm(line[0])
        if len(text) < 4:
            continue
        # Longer names first, so a "Kaya and Sange" line is not counted as "Kaya".
        exact = [n for n in names if f" {n} " in f" {text} "]
        if exact:
            found.append((names[max(exact, key=len)], line))
            continue
        inside = next((p for middle, top, p in parts if line[2] > top + 100
                       and middle - 130 < line[1] < middle + 130 and abs(line[1] - middle) > 5), {})
        partial = [k for n, k in inside.items() if len(text) >= 5 and (n.endswith(" " + text) or n.startswith(text + " "))]
        if len(partial) == 1:
            found.append((partial[0], line))
            continue
        best = closest(tuple(inside), text, .7) if inside else closest(fuzzy, text, .84)
        if best:
            found.append(((inside or names)[best], line))
    return found


def find_augments(catalog, hero, lines):
    """Augment text: the ability name and one of its labels appear around the same box."""
    candidates = [a for a in hero_augments(catalog, hero) if a["name"]]
    found, seen = [], set()
    for line in lines:
        text, x, y = norm(line[0]), line[1], line[2]
        near = " ".join(norm(o[0]) for o in lines if abs(o[1] - x) < 300 and 0 <= o[2] - y < 160)
        for augment in candidates:
            if norm(augment["name"]) not in text or augment["key"] in seen:
                continue
            if any(norm(label) in near for label in augment["labels"] if label):
                seen.add(augment["key"])
                found.append((augment, line))
    return found


def shop_visible(offered, lines):
    return len(offered) >= 2 or any("reroll" in norm(line[0]) for line in lines) or choice_screen(lines)


def screen_relevant(lines):
    """Cheap pre-filter, so the expensive matching never runs during play."""
    return choice_screen(lines) or any(re.match(r"\s*total\b", line[0].lower()) for line in lines)


def choice_screen(lines):
    """"Pick one" screens like a souvenir or NPC offer; they show no item names or reroll."""
    import npc  # npc.py uses this module too
    return any("choose your" in norm(line[0]) for line in lines) or npc.who(lines) is not None


def choice_titles(catalog, lines):
    """Known card names on the choice screen. Countdowns and misread text must stay out of the signature,
    or the answer is taken for "screen changed" and discarded."""
    if not choice_screen(lines):
        return ()
    texts = {norm(line[0]) for line in lines}
    return tuple(sorted(n for n in catalog.souvenirs if norm(n) in texts))


def check_picks(picks, gold, lines):
    """Checks the model's answer: drop what is not on screen, never let it say BUY when the gold is short."""
    checked, spent = [], 0
    for pick in picks:
        line = find_label(pick["label"], lines)
        if not line:
            continue
        action, price = pick["action"], pick.get("price")
        if action == "buy" and gold is not None and price is not None:
            if spent + price > gold:  # the BUYs together must fit the gold
                action = "save"
            else:
                spent += price
        checked.append({**pick, "action": action, "line": line,
                        "verified": gold is not None and price is not None})
    return checked


def find_label(label, lines):
    """The OCR line of the name Sonnet gave, as written on screen."""
    wanted = norm(label)
    if len(wanted) < 3 or not lines:
        return None
    ratio = lambda line: (1.0 if wanted in norm(line[0])
                          else SequenceMatcher(None, wanted, norm(line[0])).ratio())
    best = max(lines, key=ratio)
    return best if ratio(best) >= .75 else None


def single_target(picks, reroll, lines):
    """The single on-screen target: the first "buy"; if there is nothing to buy and it says reroll, the reroll button."""
    for pick in picks:
        if pick["action"] == "buy":
            return pick["line"], "BUY"
    if reroll:
        for line in lines:
            text = norm(line[0])
            if "reroll" in text or "free" in text or "deitir" in text:
                return line, "REROLL"
    return None


def screen_price(line, lines):
    """The price right below the item name (the number on screen, discount/augment included)."""
    _, x, y, _, h = line
    below = [(o[2] - y, o[0]) for o in lines if 0 < o[2] - y < max(3 * h, 64) and abs(o[1] - x) < 6 * h]
    for _, text in sorted(below):
        numbers = re.findall(r"\d{1,2}[.,]\d{3}|\d{3,5}", text)
        if numbers:  # "450 700": the last one is the current price
            return int(re.sub(r"[.,]", "", numbers[-1]))
    return None


def quick_pick(catalog, focus, offered, lines, gold, owned):
    """Without waiting: the most expensive missing component of the target item on screen that fits the gold."""
    target = next((k for k, v in catalog.items.items() if v["name"] == focus and not v["recipe"]), None)
    if not target or gold is None:
        return None
    need, _ = missing_parts(catalog, target, owned)
    fits = []
    for key, line in offered:
        if key in need:
            price = screen_price(line, lines)  # the catalog price knows nothing of inflation/discount
            if price is not None and price <= gold:
                fits.append((price, line))
    return max(fits, key=lambda f: f[0])[1] if fits else None


PLUS_ONE = 44  # start of the "+1" text with three life slots, same measure
HEART_OFFSETS = (-72, -32, 5)  # relative to the middle of the "Lives" text, pixels at 1440p


def lives_line(lines):
    return next((line for line in lines if norm(line[0]) == "lives"), None)


def lives_left(image, lines):
    """Number of red hearts in the lives panel; None if the panel is not visible. Pixels instead of the model."""
    anchor = lives_line(lines)
    if not anchor:
        return None
    if any("max lives" in norm(o[0]) or re.match(r"at ma[xyk]\b", o[0].lower()) and 60 < o[2] - anchor[2] < 200
           for o in lines):
        return 3  # at full lives the hearts are drawn dim and shifted, not read from pixels
    _, x, y, w, h = anchor
    if not any(60 < line[2] - y < 200 and abs(line[1] + line[3] / 2 - x - w / 2) < 90
               and re.search(r"\d{3}", line[0]) for line in lines):
        return None  # if the life price is not visible the panel is not what we expect: make no claim
    if any(o[1] < x + w / 2 + 180 and o[1] + o[3] > x + w / 2 - 180 and 30 < o[2] + o[4] / 2 - y - h / 2 < 165 and re.search(r"[^\W\d_]{3}", o[0])
           for o in lines):
        return None  # a tooltip over the hearts (17 Dec: it hid the red one and "LIFE" was shown with one life left)
    scale, middle, count = image.height / 1440, x + w / 2, 0
    # when a life slot is sold two hearts remain and the group is centered: hearts are located relative to the white "+1" on the right
    left, top = int(middle), int(y + h / 2 + 64 * scale)
    strip = image.crop((left, top, int(left + 80 * scale), int(top + 20 * scale))).convert("RGB")
    white = [i for i in range(strip.width) if sum(min(strip.getpixel((i, j))) > 165 for j in range(strip.height)) >= 2]
    shift = white[0] / scale - PLUS_ONE if white and white[0] / scale > 2 else 0
    # four-life account (5% of players): the group shifts half a heart right, with one more heart on the left (computed, not seen on screen)
    places = [d + 19 for d in (HEART_OFFSETS[0] - 38, *HEART_OFFSETS)] if 13 < shift < 25 else [d + min(0, shift) for d in HEART_OFFSETS]
    for dx in places:
        cx, cy, r = middle + dx * scale, y + h / 2 + 74 * scale, 12 * scale
        box = image.crop((int(cx - r), int(cy - r), int(cx + r), int(cy + r))).convert("RGB")
        raw = box.tobytes()
        red = sum(1 for i in range(0, len(raw), 3) if raw[i] > 110 and raw[i + 1] < 70 and raw[i + 2] < 70)
        count += red > len(raw) // 3 * 0.3
    return count


def columns(catalog, lines):
    """Shop columns: (item_key, title line, total price on screen)."""
    names = name_keys(catalog)
    found = []
    for total in lines:
        # the tooltip can cover the first letter: "roTAL: 1.800"
        price = total_price(total, lines)
        if price is None:
            continue
        middle = total[1] + total[3] / 2
        # 130-190: title band; the name in the tooltip above ("ASSAULT CUIRASS", y 64) was mistaken for a column
        band = [o for o in lines if 130 < o[2] < 190 and 5 * total[4] < total[2] - o[2] < 14 * total[4]
                and abs(o[1] + o[3] / 2 - middle) < 8 * total[4]]
        above = [(o[2], o, title_key(names, o[0])) for o in band if title_key(names, o[0])] \
            or [(o[2], o, title_guess(names, o[0])) for o in band if title_guess(names, o[0])]
        if above:
            _, title, key = min(above, key=lambda a: a[0])
            found.append((key, title, price))
    for title in lines:  # the column of an item with no components (Aghanim's Shard) has no TOTAL; the price is on its single card
        if not 130 < title[2] < 190 or title[1] > 1900:
            continue
        key = title_key(names, title[0])
        if not key or catalog.items[key]["parts"] or key in [k for k, _, _ in found]:
            continue
        middle = title[1] + title[3] / 2
        card = next((o for o in lines if 360 < o[2] < 440 and abs(o[1] - middle) < 260 and title_key(names, o[0]) == key), None)
        price = card and screen_price(card, lines)
        if price:  # "1.162" -> "162": an upper bound instead of a price that lost a digit
            cost = catalog.items[key]["cost"]
            found.append((key, title, price if price >= .6 * cost else int(cost * 1.05)))
    for title in lines:  # while the cursor is over the column the "TOTAL:" text is not read, only the number remains
        key = 130 < title[2] < 190 and title[1] < 1900 and title_key(names, title[0])
        if not key or key in [k for k, _, _ in found]:
            continue
        middle = title[1] + title[3] / 2
        bare = [o for o in lines if 305 < o[2] < 350 and -40 < o[1] - middle < 40 and re.fullmatch(r"\W*(\d{1,2}[.,]\d{3}|\d{3})\D{0,3}", o[0])]
        if len(bare) == 1:
            found.append((key, title, int(re.sub(r"\D", "", bare[0][0]))))
    return found


def total_price(line, lines):
    """The number on a "TOTAL: 2.755" line; if OCR split it ("TOTAL: 1," + "843"), joined with its neighbour.
    A half number is never returned."""
    found = re.search(r"o?tal\b\s*[:;.]?(.*)", line[0].lower())
    if not found or len(line[0]) > 22:
        return None
    _, x, y, w, h = line
    beside = [o for o in lines if abs(o[2] - y) < h and 0 < o[1] - x - w < 5 * h and re.match(r"\d", o[0])]
    whole = r"\s*(\d{1,2}[.,]\d{3}|\d{2,3}(?![\d.,]*\d))"
    hit = re.match(whole, found[1])
    if not hit and beside and line[0].strip()[-1:] in ":;.,":
        hit = re.match(whole, tidy(found[1] + min(beside, key=lambda o: o[1])[0]))
    return int(re.sub(r"\D", "", hit[1])) if hit else None


def unread_columns(catalog, lines):
    """Number of columns where the TOTAL text is visible but the item or price could not be read."""
    totals = [o for o in lines if re.search(r"o?tal\s*[:;.]", o[0].lower()) and 200 < o[2] < 420 and len(o[0]) <= 22]
    known = columns(catalog, lines)
    names = name_keys(catalog)
    titles = [title for _, title, _ in known]
    bare = [o for o in lines if 130 < o[2] < 190 and o[1] < 1900 and title_key(names, o[0]) and o not in titles]
    return max(len(bare), len(totals) - len(known))


def settled(catalog, lines):
    """Has the shop settled? On opening the titles slide down from above (y 132-157) and stop at 162-167 once settled."""
    return max((title[2] for _, title, _ in columns(catalog, lines)), default=0) >= 160


def fold(text):
    """Thin letters that OCR confuses count as one letter: "DtVtNtTY" = "DIVINITY"."""
    return re.sub(r"[tl1|]", "i", text)


def title_key(names, text):
    """Title name; if half of it is covered, accepted only when it fits the end of exactly one item."""
    text = norm(text)
    if text in names:
        return names[text]
    if len(text) < 8:
        return None
    text = re.sub(r"^\W+|\W+$", "", text)
    for same in (lambda n: fold(n) == fold(text), lambda n: n.endswith(text), lambda n: fold(n).startswith(fold(text))):
        hits = [k for n, k in names.items() if same(n)]
        if len(hits) == 1:
            return hits[0]
    close = [k for n, k in names.items() if abs(len(n) - len(text)) < 3
             and SequenceMatcher(None, n, text).ratio() >= .88]
    return close[0] if len(close) == 1 else None


def title_guess(names, text):
    """A title half covered by the cursor or misread ("BRACEF", "POWER TREAt", "DRAGON"). Only above a TOTAL line, where it can be nothing
    else: the one item that begins or ends like this, or the most similar one if no other comes close."""
    text = norm(re.sub(r"(?i)\W*pin\s?item\W*$", "", text))
    if len(text) < 6:
        return None
    whole = [k for n, k in names.items() if n.startswith(text) or n.endswith(text)]
    if whole:
        return whole[0] if len(whole) == 1 else None
    (top, key), (second, _) = sorted(((SequenceMatcher(None, n, text).ratio(), k) for n, k in names.items()), reverse=True)[:2]
    return key if top >= .74 and top - second >= .1 else None


def closure(catalog, keys):
    keys, todo = set(), list(keys)
    while todo:
        key = todo.pop()
        if key not in keys and key in catalog.items:
            keys.add(key)
            todo += catalog.items[key]["parts"]
    return keys


def quick_pin(catalog, focus, build_names, lines, gold, owned):
    """A column that cannot be finished in this shop but is wanted: target > build path > one whose components are in hand."""
    if gold is None:
        return None
    build = closure(catalog, [k for k, v in catalog.items.items() if v["name"] in build_names])
    ranked = []
    for key, title, total in columns(catalog, lines):
        have = sum(catalog.items[p]["cost"] for p in catalog.items[key]["parts"]
                   if p in owned and p in catalog.items)
        rank = (catalog.items[key]["name"] == focus, key in build, have)
        if total > gold and any(rank):
            ranked.append((rank, title))
    return max(ranked)[1] if ranked else None


def ready_columns(catalog, lines, owned):
    """Columns with all components in hand and a free recipe (Power Treads, Force Boots): no total price, it only says "Craft"."""
    names = name_keys(catalog)
    known = {k for k, _, _ in columns(catalog, lines)}
    found = [(title_key(names, o[0]), o) for o in lines if 130 < o[2] < 190 and o[1] < 1900]
    return [(key, line, 0) for key, line in found if key and key not in known and key not in owned
            and catalog.items[key]["parts"] and not missing_parts(catalog, key, owned)[0]]


def craft_head(lines):
    """The "CRAFTABLE FROM INVENTORY:" label. The tooltip of the item just combined covers it while the price of the first box stays visible
    (17 Dec: Sabatons was payable, for a second the Augment Upgrader was suggested instead and the player bought it)."""
    head = next((o for o in lines if "craftable" in o[0].lower()), None)
    box = next((o for o in lines if 1070 < o[2] < 1095 and 1255 < o[1] + o[3] / 2 < 1312 and re.fullmatch(r"\W*(\d[.,]\d{3}|\d{3})\D{0,3}", o[0])), None)
    return head or box and ["", 790., box[2] - 3, 323., 15.]


def craftable(catalog, lines, owned, free=()):
    """"Craftable from inventory" line: items whose components are in hand -> [(key, price, price line)].
    free: items that can appear on this line even if the recipe is free (Bloodstone, Harpoon). The line shows only when
    there is something to combine; if its price is unreadable and there is a free candidate, that is the item shown."""
    head = craft_head(lines)
    if not head:
        return []
    glued = re.match(r"(.*\D)(\d[\d.,]{2,5})\D{0,3}$", head[0])  # label and first price read as one line (17 Dec: "... INVENTORY: 210")
    if glued:
        head = [glued[1], head[1], head[2], 323., head[4]]
        lines = [*lines, [glued[2], head[1] + 473, head[2] + 2, 45., 16.]]
    covered = not head[0]  # label not read: only a price that fits a recipe in hand counts
    ready = {}
    for key, item in catalog.items.items():
        if item["recipe"] or key in owned:
            continue
        for option in item["options"]:
            solid = [p for p in option if "recipe" not in p]
            if solid and not Counter(solid) - Counter(owned):
                ready[key] = sum(catalog.items[p]["cost"] for p in option if p in catalog.items and p not in solid)
    found = []
    for line in lines:
        text = re.sub(r"[.,]", "", line[0])
        price = re.match(r"\D{0,3}(\d{3,5})\D{0,3}$", text)
        if not price or abs(line[2] - head[2]) > 14 or not head[1] + head[3] < line[1] < 1900:
            continue
        price = int(price[1])
        names = [k for k, cost in ready.items() if cost == price]
        if len(names) != 1:  # prices can be 3% inflated (1,300 -> 1,339): the nearest candidate, if the others are far off
            names = [k for k, cost in ready.items() if -.12 * cost <= price - cost <= .08 * price]  # discount paid with a life: -10%
        if len(names) != 1 and len(ready) == 1 and not covered:
            names = list(ready)  # discounted recipe: still that one if there is a single candidate
        if len(names) == 1:
            found.append((names[0], price, line))
    zero = [k for k, cost in ready.items() if not cost and k in free]
    if zero and not covered:
        row = [o for o in lines if abs(o[2] - head[2]) <= 14 and head[1] + head[3] < o[1] < 1900]
        mark = next((o for o in row if re.fullmatch(r"\W*(0|o|free|craft|bedava)\W*", o[0].lower())), None)
        if not mark and not any(re.search(r"\d{3}", o[0]) for o in row):  # price position of the first box, from the recordings
            mark = ["0", head[1] + 456, head[2] + 3, 51.0, 15.0]
        if mark:
            found.append((max(zero, key=lambda k: catalog.items[k]["cost"]), 0, mark))
    return found


def pin_states(catalog, image, lines):
    """{column: True pinned | False not pinned | None covered, unknown}. A pinned column has a purple background."""
    scale, states = image.height / 1440, {}
    for key, title, _ in columns(catalog, lines):
        middle, tones = title[1] + title[3] / 2, []
        # with half the title covered the midpoint shifts: snap to the nearest of the four known column centers
        middle = min((x * scale for x in COLUMN_CENTERS), key=lambda x: abs(x - middle))
        for dx in (-165, 165):
            x, y = int(middle + dx * scale), int(title[2] + 130 * scale)
            raw = image.crop((x - 5, y - 5, x + 5, y + 5)).convert("RGB").tobytes()
            tones.append([sum(raw[i::3]) / (len(raw) // 3) for i in range(3)])
        if min(blue - green for _, green, blue in tones) > 18:  # measured: pinned 25-26, others <=13
            states[key] = True
        else:  # empty panel: (22-31, 16-23, 26-36)
            plain = all(18 < r < 36 and 12 < g < 27 and 5 < bl - g < 17 for r, g, bl in tones)
            states[key] = False if plain else None
    head = panel_head(lines)
    if head:  # pin of the augment panel: pinned purple (141, 121, 182), unpinned (77, 62, 70)
        x, y, r = int(head[1] + head[3] + 30 * scale), int(head[2] + 7 * scale), int(14 * scale)
        raw = image.crop((x - r, y - r, x + r, y + r)).convert("RGB").tobytes()
        red, green, blue = (sum(raw[i::3]) / (len(raw) // 3) for i in range(3))
        states["augment"] = blue - green > 35
        # a bought augment stays but fades: brightest 5% of its name is 45-86, 120-165 if unaffordable, 180+ if buyable (1,633 panels)
        name = sorted(image.crop(tuple(round(v) for v in (head[1] - 93 * scale, head[2] + 50 * scale, head[1] + 176 * scale,
                                                          head[2] + 74 * scale))).convert("L").tobytes())
        states["sold"] = sum(name[-(len(name) // 20):]) / (len(name) // 20) < 100
    states["faded"] = [o for o in lines if o[1] > 1880 and 330 < o[2] < 1000 and len(norm(o[0])) > 4 and faded(image, o)]
    return states


def faded(image, line):
    """A bought limited time offer stays on the screen but fades: the brightest 5% of its name is 75-85, 150+ if for sale (1,177 offers).
    Darker than that, the whole shop is fading in or out."""
    tones = sorted(image.crop(tuple(round(v) for v in (line[1], line[2], line[1] + line[3], line[2] + line[4]))).convert("L").tobytes())
    top = tones[-max(1, len(tones) // 20):]
    return bool(top) and 70 < sum(top) / len(top) < 100


def panel_head(lines):
    """The "AUGMENTS" title at the top right."""
    return next((o for o in lines if o[1] > 1900 and 130 < o[2] < 200 and norm(o[0]).startswith("augments")), None)


def pinned_column(catalog, image, lines):
    """The cheapest to finish among the pinned columns."""
    pins = pin_states(catalog, image, lines)
    return min(((t, k) for k, _, t in columns(catalog, lines) if pins.get(k)), default=(0, None))[1]


def gold_line(lines):
    """The gold counter below the shop; its 2560x1440 position if not read."""
    return next((o for o in lines if 1150 < o[2] < 1205 and 1020 < o[1] < 1150 and re.search(r"\d{2}", o[0])),
                ["altın", 1040., 1172., 125., 30.])


def screen_gold(lines, gold=None):
    """Gold on screen (GSI can lag after spending): the number if both counters agree,
    otherwise the one that is lower than GSI; a number with its first or last digits unread (1,119 -> 119; 1,560 -> 1, 370 -> 3: 1080p
    test, 18 Dec) does not count."""
    def reading(left, right, top, bottom):
        for o in lines:
            # gold and the reroll button can be read as one line: "1,156 Re-roll Shop FREE (2)"
            hit = re.match(r"\D{0,3}(\d{1,2}[.,]\d{3}|\d{1,3})(\D{0,2}$|\s+(\S{1,3}\s+)?[DCRO]\S{2,}\s?\S{3,})", o[0])
            if hit and left < o[1] < right and top < o[2] < bottom:
                return int(re.sub(r"\D", "", hit[1]))
    shop, corner = reading(1020, 1150, 1150, 1205), reading(2330, 2450, 1360, 1410)
    if shop is not None and shop == corner:
        return shop
    lower = [n for n in (shop, corner) if n is not None and gold and n < gold and not str(gold).endswith(str(n)) and not str(gold).startswith(str(n))]
    return min(lower) if lower else None


def unpriced(catalog, hero, lines):
    """Card names with no price read below them; the second, enlarged read is done for these."""
    titles = [title for _, title, _ in columns(catalog, lines)]
    missing = []
    for _, line in find_items(catalog, lines, hero):
        _, x, y, _, h = line
        if line in titles or y < 350:
            continue
        below = [o[0] for o in lines if 0 < o[2] - y < 3.2 * h and abs(o[1] - x) < 7 * h]
        if not any(re.search(r"\d{1,2}[.,]\d{3}|\d{3,5}|owned", text.lower()) for text in below):
            missing.append(line)
    return missing


def unnamed(lines):
    """Prices sitting at a card name's place (68 pixels left of the column middle) with no name read above them: "SHAWL", "WIND LACE"."""
    return [o for o in lines if 400 < o[2] < 1000 and re.fullmatch(r"\W*[\d.,]{3,6}\D{0,3}", o[0])
            and any(abs(o[1] - center + 68) < 8 for center in COLUMN_CENTERS)
            and not any(14 <= o[2] - q[2] <= 40 and abs(q[1] - o[1]) < 160 and re.search("[A-Za-z]{3}", q[0]) for q in lines)]
