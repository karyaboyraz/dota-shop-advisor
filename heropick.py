"""Hero selection screen: the strongest hero that is open and that the player has not finished yet.

The grid is the same for everybody: four groups by attribute, each sorted by the game's internal name; a hero that cannot be taken is
drawn in grey. The anchors are the coloured attribute icons, not the words, so it works in every language. hero_power.json holds the win points
of each hero on difficulty 5 (1,668 replays, teammates' strength removed, error about 2.4). Pairs, the number of melee heroes and of supports
were tested on 2,049 teams: they add nothing to the strength of the single heroes, so the team only matters for who is still free.
"""
import json
from pathlib import Path

POWER = json.loads((Path(__file__).parent / "hero_power.json").read_text(encoding="utf-8"))
GRID = (("axe", "dawnbreaker", "kunkka", "largo", "legion_commander", "mars", "shredder", "spirit_breaker"),
        ("gyrocopter", "hoodwink", "kez", "mirana", "sniper", "troll_warlord", "ursa"),
        ("bex", "crystal_maiden", "dark_seer", "invoker", "keeper_of_the_light", "lina", "muerta", "oracle"),
        ("arc_warden", "dazzle", "marci", "snapfire", "techies", "venomancer", "void_spirit", "windrunner"))
ICONS = (0, 632, 1189, 1822)  # centers of the attribute icons, relative to the first, 1440p
STEP, WIDE, HIGH, LEFT, DOWN = 76.4, 65, 108, -16, 27  # portraits: distance, size, offset from the icon's center
ROW = (1100, 1155)  # the icons are in this band
COLOURS = (lambda r, g, b: r > 190 and 40 < g < 130 and b < 90, lambda r, g, b: g > 190 and r < 130 and b < 140,
           lambda r, g, b: b > 190 and g > 170 and r < 110)


def choosing(raw):
    """Outside the running game (cheap: no look at the screen during combat)."""
    return (((raw or {}).get("map") or {}).get("game_state") or "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS") != "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"


def anchors(image):
    """(x, y, scale) of the first icon, or None if this is not the selection screen."""
    band = image.crop((0, ROW[0], image.width, ROW[1])).convert("RGB")
    raw, spots = band.tobytes(), ([], [], [])
    for i in range(0, len(raw), 6):  # every second pixel
        for spot, like in zip(spots, COLOURS):
            if like(raw[i], raw[i + 1], raw[i + 2]):
                spot.append((i // 3 % band.width, i // 3 // band.width))
    middle = []
    for n, spot in enumerate(spots):
        near = 60 if n == 0 else band.width  # the first icon stands at the left edge; a red portrait must not pull it
        xs = sorted(x for x, _ in spot if x < near or n)
        if len(xs) < 40:
            return None
        x = xs[len(xs) // 2]
        own = [(a, b) for a, b in spot if abs(a - x) < 26]
        if len(own) < 40:
            return None
        middle.append((sum(a for a, _ in own) / len(own), sum(b for _, b in own) / len(own)))
    scale = (middle[2][0] - middle[0][0]) / ICONS[2]
    if not .9 < scale < 1.1 or abs(middle[1][0] - middle[0][0] - ICONS[1] * scale) > 12 or max(y for _, y in middle) - min(y for _, y in middle) > 6:
        return None
    return middle[0][0], ROW[0] + sum(y for _, y in middle) / 3, scale


def portraits(image):
    """{hero: (x, y, w, h)} on the selection screen, {} elsewhere."""
    found = anchors(image)
    if not found:
        return {}
    x, y, scale = found
    return {hero: (x + (ICONS[g] + LEFT + STEP * i) * scale, y + DOWN * scale, WIDE * scale, HIGH * scale)
            for g, group in enumerate(GRID) for i, hero in enumerate(group)}


def colour(image, box):
    """How colourful a portrait is: locked heroes are grey."""
    x, y, w, h = box
    raw = image.crop((max(0, round(x + 4)), round(y + 4), round(x + w - 4), round(y + h - 4))).convert("RGB").resize((20, 32)).tobytes()
    return sum(max(raw[i:i + 3]) - min(raw[i:i + 3]) for i in range(0, len(raw), 3)) / (len(raw) // 3)


GREY = 21  # locked 5-16, open 26-116 (two captures, one while the panel fades)


def best(image, finished=()):
    """(hero, box) to take, or None."""
    open_ = {hero: box for hero, box in portraits(image).items() if hero not in finished and colour(image, box) > GREY}
    if not open_:
        return None
    hero = max(open_, key=lambda h: POWER.get(h, 0))
    return hero, open_[hero]


class Finished:
    """Heroes the player has already won with: not suggested again. Kept in run/finished.json, a plain list that can be edited by hand."""

    def __init__(self, path):
        self.path, self.heroes, self.seen, self.noted = Path(path), [], None, None
        if self.path.exists():
            self.heroes = json.loads(self.path.read_text(encoding="utf-8"))

    def note(self, raw, hero=None):
        """What the game reports around the selection and the end of a match, one line per change: to check the two names used above."""
        world = (raw or {}).get("map") or {}
        mark = [world.get("game_state"), world.get("win_team"), hero]
        if mark != self.noted and mark[0]:
            self.noted = mark
            self.path.parent.mkdir(exist_ok=True)
            with open(self.path.with_name("states.log"), "a", encoding="utf-8") as log:
                log.write(json.dumps(mark) + "\n")

    def watch(self, raw):
        """The game itself says who won."""
        world, hero, team = ((raw or {}).get(k) or {} for k in ("map", "hero", "player"))
        winner, name = world.get("win_team"), str(hero.get("name") or "").replace("npc_dota_hero_", "")
        if winner in (None, "none") or self.seen == world.get("matchid"):
            return
        self.seen = world.get("matchid")
        if winner == team.get("team_name", "radiant") and name in POWER and name not in self.heroes:
            self.heroes.append(name)
            self.path.parent.mkdir(exist_ok=True)
            self.path.write_text(json.dumps(self.heroes), encoding="utf-8")
