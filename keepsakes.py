"""Which souvenirs are held. The game does not report them; the icon in the bottom panel is compared with the cards offered earlier."""
import json
import time

PANEL = {1: (2093,), 2: (2064, 2123), 3: (2035, 2093, 2152)}  # icon centers by number held, 1440p
PANEL_Y, PANEL_R, CARD_UP, CARD_R = 1378, 30, 80, 44  # a card's icon is 80 px above its name
SPOTS = [(i / 5, j / 5) for i in range(-3, 4) for j in range(-3, 4)]
NEAR = 27  # mean color difference; in 9 recorded matches the right card was at 14-25, the closest wrong one at 28


def picture(image, x, y, radius):
    """Colors at 49 spots of a round icon."""
    k = image.height / 1440
    r = max(1, round(radius * k / 10))
    out = []
    for dx, dy in SPOTS:
        cx, cy = (x + dx * radius) * k, (y + dy * radius) * k
        box = image.crop((int(cx - r), int(cy - r), int(cx + r), int(cy + r))).convert("RGB").resize((1, 1), 4)
        out.append(box.getpixel((0, 0)))
    return out


def distance(one, two):
    return sum(abs(a - b) for p, q in zip(one, two) for a, b in zip(p, q)) / (3 * len(one))


class Keepsakes:
    def __init__(self, path=None):
        self.path, self.offered, self.held = path, {}, []
        try:
            if path and time.time() - path.stat().st_mtime < 5400:  # anything older belongs to another match
                saved = json.loads(path.read_text(encoding="utf-8"))
                self.offered, self.held = saved["offered"], saved["held"]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def save(self):
        if self.path:
            self.path.parent.mkdir(exist_ok=True)
            self.path.write_text(json.dumps({"offered": self.offered, "held": self.held}), encoding="utf-8")

    def offer(self, image, cards):
        """cards: [(souvenir name, its text line)] on a choice screen."""
        fresh = {name: picture(image, x + w / 2, y + h / 2 - CARD_UP, CARD_R) for name, (_, x, y, w, h) in cards if name not in self.offered}
        if fresh:
            self.offered.update(fresh)
            self.save()

    def look(self, image):
        """Names held, left to right; None for an icon that matches no card. The last answer stays if the panel is covered."""
        best = None
        for count, centers in PANEL.items():
            icons = [picture(image, x, PANEL_Y, PANEL_R) for x in centers]
            names = [min(((distance(icon, card), name) for name, card in self.offered.items()), default=(999, None)) for icon in icons]
            score = max(d for d, _ in names)
            if score < NEAR and (best is None or count > len(best)):
                best = [name for _, name in names]
        if best and best != self.held:
            self.held = best
            self.save()
        return self.held
