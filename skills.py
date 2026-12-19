"""Skill points: while the game shows a point to spend, frame the ability the popular order takes next.

The order is skills.json: the most common 15-point order of each hero in this mode (sweetdotahub.ru/balagan, 18 Dec 2026,
18.1M runs) and the souvenirs that go with maxing another ability first. A held souvenir of that kind swaps that ability with the
one the order maxes first; a souvenir that makes the ultimate learnable at level 1 puts the ultimate first.

The bar is read from the screen (the game data has no abilities block): under each icon a row of pips, gold = learned, black =
not; the ability that can take a point has a yellow strip between its "+" button and its icon. 4 abilities: pips 11 px wide,
17 apart, middle row y 1345, icons 86.8 apart; Troll Warlord's 6: row y 1339, icons 77 apart; an ability with 5 levels (an
augment) has 5 narrower pips. The bar is centred at x 1219. Checked on 1,405 recorded screens of 6 heroes (16-18 Dec 2026): the
number of pip rows matched the hero on all but 5 (a dead hero's grey bar, a tooltip), learned pips matched the hero's level, and
the strip was lit on 48 screens, each with a point free, never without one.
"""
import json
import time
import traceback
from collections import Counter
from pathlib import Path

from PIL import Image

DATA = Path(__file__).with_name("skills.json")
LEFT, TOP, RIGHT, BOTTOM, CENTER = 960, 1195, 1460, 1352, 1219  # 1440p
ROWS = range(1336, 1349)  # pip rows searched (4 abilities: 1345, 6: 1339)
WIDE, NARROW = (36, 72, 1261, 73), (33, 66, 1260, 66)  # icon half width, width, top, height: 4 abilities / 6
SLOTS = {1345: (86.8, 4), 1339: (77, 6)}  # icon pitch and icon count by pip row
_heroes = None


def heroes():
    global _heroes
    if _heroes is None:
        try:
            _heroes = json.loads(DATA.read_text(encoding="utf-8"))["heroes"]
        except (OSError, ValueError, KeyError):
            _heroes = {}
    return _heroes


def crop(image):
    """The bar of a whole screen of any 16:9 size, in 1440p pixels."""
    scale = image.height / 1440
    size = (RIGHT - LEFT, BOTTOM - TOP)
    box = (LEFT, TOP, RIGHT, BOTTOM)
    return image.crop(box) if scale == 1 else image.resize(size, Image.BICUBIC, box=[v * scale for v in box])


def grab(area, sct):
    """Only the bar, straight from the screen: about 0.1 of a full capture. area: the game's client area."""
    left, top, width, height = area
    scale = height / 1440
    side = (2560 - width / scale) / 2  # a non-16:9 screen: the HUD is centred (untested)
    shot = sct.grab({"left": round(left + (LEFT - side) * scale), "top": round(top + TOP * scale),
                     "width": round((RIGHT - LEFT) * scale), "height": round((BOTTOM - TOP) * scale)})
    part = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    return part if part.size == (RIGHT - LEFT, BOTTOM - TOP) else part.resize((RIGHT - LEFT, BOTTOM - TOP), Image.BICUBIC)


def _kind(at, x, y):
    found = [at(x, y + d) for d in (-1, 0, 1)]
    r, g, b = (sum(c) / 3 for c in zip(*found))
    if r > 130 and g > 100 and r - b > 35:
        return "G"  # learned
    if max(r, g, b) < 30:
        return "D"  # not learned
    if 15 < r < 120 and b < .6 * r and r - b > 15:
        return "N"  # dark core of the glowing next pip
    return "."


def _groups(at, y):
    runs, x = [], LEFT
    while x < RIGHT:
        k, end = _kind(at, x, y), x
        while k != "." and end + 1 < RIGHT and _kind(at, end + 1, y) == k:
            end += 1
        if k != "." and 6 <= end - x + 1 <= 13:
            runs.append((x, end, k))
        x = end + 1
    out = []
    for run in runs:
        if out and 11 <= run[0] - out[-1][-1][0] <= 20:
            out[-1].append(run)
        else:
            out.append([run])
    return [g for g in out if 3 <= len(g) <= 7]


def _lit(at, x, y):
    p = at(x, y)
    return p[0] > 165 and p[1] > 130 and p[0] - p[2] > 80


def glowing(part):
    """Cheap first look (most reads stop here): is the yellow strip lit anywhere over the bar."""
    pixels = part.load()
    return sum(_lit(lambda x, y: pixels[x - LEFT, y - TOP], x, y) for x in range(LEFT, RIGHT, 4) for y in (1253, 1255)) >= 6


def read(part):
    """[{x, level, most, learnable, box}] left to right for the abilities that have levels; [] if the bar is not readable.
    box: the "+" button and the icon, the place to frame (1440p)."""
    pixels = part.convert("RGB").load()

    def at(x, y):
        return pixels[x - LEFT, y - TOP]
    y, found = max(((y, _groups(at, y)) for y in ROWS), key=lambda t: (sum(len(g) for g in t[1]), t[0] in (1345, 1339)))
    if not found or any(not 70 <= b[0][0] - a[0][0] <= 100 for a, b in zip(found, found[1:]) if len(a) == len(b)):
        return []
    layout = 1345 if y >= 1342 else 1339
    half, width, top, height = WIDE if layout == 1345 else NARROW
    out = []
    for group in found:
        c = (group[0][0] + group[-1][1]) / 2
        pips = "".join(k for _, _, k in group)
        spots = [(round(c) + d, y) for d in range(-half + 4, half - 3, 4) for y in (1253, 1255)]
        lit = sum(_lit(at, x, y) for x, y in spots) / len(spots) >= .3
        out.append({"x": c, "level": pips.count("G"), "most": len(pips), "learnable": lit or "N" in pips,
                    "box": (c - half - 4, 1203, width + 8, top + height - 1203)})
    return out


def pick(hero, bar, souvenirs=(), points=None):
    """The ability (name) to put the point in, or None: no point, a bar that does not fit the hero, or a hero without data.
    points: hero level minus automatic attribute levels from the game data; no point is left once that many are learned
    (a yellow light in the fight must not pass for the strip)."""
    info = heroes().get(hero)
    if not info or len(bar) != len(info["bar"]):
        return None
    if not 3 <= bar[-1]["most"] <= 4 or any(not 4 <= a["most"] <= 5 for a in bar[:-1]):
        return None  # basics have 4 levels (5 with an augment), the ultimate 3 (4 with a souvenir): anything else is a misread
    level = {name: a["level"] for name, a in zip(info["bar"], bar)}
    if points is not None and sum(level.values()) - sum(level[t] for t in info.get("mirrors", {}).values()) >= points:
        return None
    can = {name for name, a in zip(info["bar"], bar) if a["learnable"] and a["level"] < a["most"]}
    can -= set(info.get("mirrors", {}).values())  # learned with its twin: one point, the twin's button
    if not can:
        return None
    order, ult = list(info["order"]), info["bar"][-1]
    for souvenir in souvenirs:
        want = info["first"].get(souvenir)
        if want:
            fours = Counter()
            top = next(n for n in order if fours.update([n]) or fours[n] == 4)  # the basic the order maxes first
            order = [want if n == top else top if n == want else n for n in order]
            break
    if any(s in info.get("ult_early", ()) for s in souvenirs):
        order = [ult] + order
    taken = Counter()
    for name in order:
        taken[name] += 1
        if name in can and level[name] < taken[name]:
            return name
    # past the order (a fifth level from an augment, a fourth ultimate level from a souvenir): the ultimate, else the first maxed
    return ult if ult in can else min(can, key=order.index)


class Skills:
    """Live: reads the bar while the shop is closed and keeps a frame on the "+" of the ability to take, after two equal reads."""

    def __init__(self, log=None):
        self.log, self.last, self.seen = log, None, None

    def frames(self, hero, part, souvenirs=(), points=None):
        if not glowing(part):
            self.last = None
            return []
        bar = read(part)
        name = pick(hero, bar, souvenirs, points)
        info = heroes().get(hero) or {}
        found = (name, tuple(a["level"] for a in bar)) if name else None
        steady, self.last = found is not None and found == self.last, found
        if not steady:
            return []
        if self.log and found != self.seen:
            self.seen = found
            try:
                with open(self.log, "a", encoding="utf-8") as out:
                    out.write(json.dumps({"t": time.strftime("%H%M%S"), "hero": hero, "levels": found[1],
                                          "learnable": [a["learnable"] for a in bar], "souvenirs": list(souvenirs),
                                          "pick": name}) + "\n")
            except OSError:
                pass
        x, y, w, h = bar[info["bar"].index(name)]["box"]
        return [(x, y, w, h, "best", "LEARN")]

    def look(self, area, sct, hero, souvenirs=(), points=None):
        """Live read of the bar in the game window; [] on any error (a side feature must not touch the shop advice)."""
        return self.safe(hero, None, souvenirs, points, area, sct)

    def safe(self, hero, part, souvenirs=(), points=None, area=None, sct=None):
        try:
            return self.frames(hero, part if part is not None else grab(area, sct), souvenirs, points)
        except Exception:
            if self.log:
                try:
                    Path(self.log).with_name("skills-error.log").write_text(traceback.format_exc(), encoding="utf-8")
                except OSError:
                    pass
            return []
