"""Inventory slot where the waiting augment or tool should go -> frames (the waiting gear and the target slot).
Reading and choosing are in sockets.py."""
import json
import re
import traceback
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache

import keepsakes
import matcher
import npc
import sockets
from advisor import after
from gamedata import hero_slug, load_pools

SHOWN = {"bex": "bexbogg", "shredder": "timbersaw", "windrunner": "windranger"}  # name the game shows on screen



def asks_for_a_socket(lines):
    """The hint above the inventory: "Choose a socket to apply this augment to", "... an augment to upgrade" (Turkish: "... bir yuva seçin").
    norm() drops "ç", and OCR reads it as "s" too (18 Dec: "bir yuva sesin" was missed, PICK stayed on the paid Amplifier)."""
    return next((line for line in lines if line[1] > 1500 and 880 < line[2] < 960 and re.search(
        r"^choose an?\b|\bse[cçgsşq]?in\b|\byuva\b", matcher.norm(line[0]))), None)


def moved(hint):
    """The window has two places, 56 pixels apart (measured on 27 recordings); the hint is centred in it, after an icon if a tool asks."""
    tool = not re.search(r"socket|yuva", matcher.norm(hint[0]))
    return 56 if hint[1] + hint[3] / 2 - (1843 if tool else 1818) > 28 else 0


class Bag:
    def __init__(self, path=None):
        self.path, self.ledger, self.tip = path, sockets.Ledger(path), None
        self.keep = keepsakes.Keepsakes(path and path.with_name("souvenirs.json"))
        self.slots = ()  # list of (item, box) for the planner
        self.gems = ()  # the augment rarities in each slot
        self.picking = False  # a marker is shown on the "Eşya seç" ("pick an item") grid
        self.asking = False  # the game asks for a socket: the card or the offer is already paid
        self.hexed = False  # the Hexed Bargain was taken, the discount is not in the prices yet
        self.urgent = False  # no shopping before the 10% discount is socketed (17 Dec: a 5,200 gold item cost 520 too much)
        self.red = None  # number of red penalties in the main slots; None if unreadable
        self.deals = {}  # Recycleseus: {table row: is there a spare component to give}; empty if the inventory was unreadable
        self.gives, self.dealt = {}, None  # {NPC: slot to give}, and for which round and inventory
        self.free = None  # empty augment sockets in the six main slots; None if unreadable
        # a socket tip is shown in one shop only: left there, it is the player's choice (18 Dec: "PUT HERE" for the same NPC augment in
        # five shops, "it keeps saying put it, put it"). {gear: [round first shown, how many such gears waited]}, kept across restarts
        self.told_path = path and path.with_name("socket-tips.json")
        # NPC gears waiting when Asmodeal was first seen: one more afterwards means the Hexed Bargain was taken. Seeing him is not enough
        # (18 Dec: "Leave" at Asmodeal turned an older NPC augment urgent, and its "PUT HERE" covered the shop advice for six shops)
        self.hex_base = None
        self.told, self.low = {}, Counter()  # low: frames in a row with fewer of a told gear (one was socketed)
        self.read_told()
        self.pending = None  # (gear, count) of the tip returned in this frame; shown() records it once the overlay displays it
        self.last = None  # (round, slots, frames, gear, urgent, gear's place) of the tip on screen: a covered item does not blink it away

    def read_told(self):
        try:
            data = json.loads(self.told_path.read_text(encoding="utf-8")) if self.told_path else {}
        except (OSError, ValueError):
            data = {}
        if data and "told" not in data:  # first form: only the gears
            data = {"told": data}
        self.told, self.hexed, self.hex_base = data.get("told", {}), data.get("hexed", False), data.get("base")

    def save_told(self):
        try:  # also called outside safe(): a full disk must not stop the overlay
            if self.told_path:
                self.told_path.write_text(json.dumps({"told": self.told, "hexed": self.hexed, "base": self.hex_base}), encoding="utf-8")
        except OSError:
            pass

    def shown(self, round_no):
        """The overlay displayed the socket tip of this frame."""
        if not self.pending:
            return
        gear, count = self.pending
        if gear not in self.told or count > self.told[gear][1]:
            self.told[gear] = [round_no or 0, count]
            self.save_told()

    def forget(self, counts):
        """A told gear that no longer waits (socketed, three clean frames in a row): a new one of the same kind gets its own tip."""
        for gear in list(self.told):
            self.low[gear] = self.low[gear] + 1 if counts[gear] < self.told[gear][1] else 0
            if self.low[gear] >= 3:
                self.told[gear][1] = counts[gear]
                if not counts[gear]:
                    del self.told[gear]
                self.low[gear] = 0
                self.save_told()

    def ignored(self, gear, count, round_no):
        """Shown in an earlier shop and left waiting: not again, unless the game asks for a socket or a new one of the same kind came."""
        told = self.told.get(gear)
        return bool(told) and told[0] < (round_no or 0) and count <= told[1]

    def new_match(self):
        if self.path:
            self.path.unlink(missing_ok=True)
        if self.keep.path:
            self.keep.path.unlink(missing_ok=True)
        self.keep = keepsakes.Keepsakes(self.keep.path)
        self.ledger, self.hexed, self.hex_base = sockets.Ledger(self.path), False, None
        self.told, self.low, self.last, self.pending = {}, Counter(), None, None
        if self.told_path:
            self.told_path.unlink(missing_ok=True)
        self.deals, self.gives, self.dealt = {}, {}, None

    def own_panel(self, hero, lines):
        """The bottom panel can also show a teammate: is the name above it our hero?"""
        slug = hero_slug(hero) or ""
        name = matcher.fold(SHOWN.get(slug, slug).replace("_", ""))
        return any(1200 < y < 1260 and x > 700 and len(name) > 1 and SequenceMatcher(
            None, name, matcher.fold(matcher.norm(text)).replace(" ", "")).ratio() > .7 for text, x, y, *_ in lines)

    @staticmethod
    def needed(catalog, items, plan):
        """Components that go into the target and the pinned items: not given to the NPC."""
        owned = rest = [k for k in items or () if k in catalog.items]
        for goal in dict.fromkeys((plan.focus, *plan.due, *plan.goals[:2])):  # in order: two targets cannot share one copy
            rest = after(catalog, goal, rest) if goal else rest
        return set(owned) - set(rest)

    def safe(self, *given):
        """Side feature: an error here must not silence the shop advice, it goes to a file."""
        try:
            return self.frames(*given)
        except Exception:
            if self.path:
                self.path.with_name("bag-error.log").write_text(traceback.format_exc(), encoding="utf-8")
            return []

    def frames(self, catalog, hero, raw, items, image, lines, plan, shop):
        """[gear frame, slot frame] or []: "put this here". shop: was the shop read in this frame."""
        self.tip, self.picking, self.urgent, self.asking, self.pending = None, False, False, asks_for_a_socket(lines), None
        if hero and matcher.choice_screen(lines):  # always our own, even while the name below is dimmed
            self.keep.offer(image, plan.gifts)
        plan.keepsakes = self.keep.held
        if not hero:
            return []
        known = sockets.gsi_slots(raw)
        found = None
        # the window is always our own (it dims the name below). OCR misses a short name ("AXE") every other frame: then the panel is
        # ours if its items are our items, read from the icons (18 Dec: "PUT HERE" and "SAVE GOLD" took turns four times in one shop)
        if not (self.asking or self.own_panel(hero, lines)):
            found = None if others_panel(hero, lines) else sockets.read_slots(image, known or items, catalog)
            mine = [slot for slot in (found or ())[:6] if slot["key"]]
            if not (mine and all(slot["match"] for slot in mine)):
                return []
        if any(y > 1290 and x > 1900 and matcher.norm(text).startswith("souven") for text, x, y, *_ in lines):
            self.keep.look(image)
            plan.keepsakes = self.keep.held
        found = found or sockets.read_slots(image, known or items, catalog)
        self.slots = [(slot["key"], slot["box"]) for slot in found or ()]
        self.gems = [[color for color in slot["colors"] if color] for slot in found or ()]
        main = [slot for slot in (found or ())[:6] if slot["key"]]
        if main and all(slot["match"] for slot in main):
            self.free = sum(slot["sockets"].count("empty") for slot in main)
            self.red = sum(kind in ("mixed", "penalty") for slot in main for kind in slot["sockets"])
        waits = sockets.waiting_all(image) if sockets.open_panel(image)[0] else None
        if shop and plan.read and plan.read.get("columns"):
            self.ledger.observe(catalog, hero, items, plan.read, plan.gold)
        events = None if waits is None else sum(w["kind"] == "event" for w in waits)
        if npc.who(lines) == "Asmodeal" and self.hex_base is None and events is not None and not hovering(lines):
            self.hex_base = events
            self.save_told()
        taken = self.hex_base is not None and events is not None and events > self.hex_base
        if (self.hexed or taken) and plan.cheap != 1:  # discount visible in the prices: it is socketed
            self.hexed, self.hex_base = False, None
            self.save_told()
        elif taken and not self.hexed:
            self.hexed = True
            self.save_told()
        self.ledger.confirm(found, waits, self.hexed)
        who, needed = npc.who(lines), self.needed(catalog, items, plan)
        state = plan.round, tuple(known or items or ())
        if main and all(slot["match"] for slot in main):
            self.dealt, self.gives = state, {name: give(catalog, hero, found, self.ledger, plan.round, needed)
                                             for name, give in sockets.GIVES.items()}
        elif state != self.dealt:  # tooltip over the inventory: keep the last reading, so the advice does not jump from "PICK" to "Leave"
            self.gives = {}
        self.deals = {"Scrap Item": bool(self.gives["Recycleseus"])} if self.gives else {}
        if who in sockets.GIVES and sockets.picker(image):
            slot = self.gives.get(who) or who == "Ditto" and sockets.copy_from(catalog, hero, found, self.ledger, plan.round)
            self.picking = bool(slot)
            return [(*(v * image.height / 1440 for v in sockets.grid(slot["slot"])), "best", "PICK")] if slot else []
        # an augment works once socketed and can then be upgraded: it goes before the tools (17 Dec: a rare souvenir augment waited four
        # shops behind an Upgrader that the player was saving)
        counts = Counter(map(gear_of, waits or ()))
        clean = main and all(slot["match"] for slot in main)
        if waits is not None and clean and not hovering(lines):
            self.forget(counts)
        for wait in sorted(waits or (), key=lambda w: {"event": 0, "augment": 1}.get(w["kind"], 2)):
            urgent, gear = wait["kind"] == "event" and self.hexed, gear_of(wait)
            if not (self.asking or urgent) and self.ignored(gear, counts[gear], plan.round):
                continue
            self.tip = sockets.best_slot(catalog, hero, known, found, wait, self.ledger, plan.round, self.asking)
            if self.tip:
                self.urgent = urgent
                scale = image.height / 1440
                if self.asking:
                    box = sockets.board(*self.tip, moved(self.asking))
                    return [(*(v * scale for v in box), "ai", "PUT HERE")]
                (x, y, w, h), (gx, gy, gw, gh) = ([v * scale for v in box] for box in (self.tip[0]["box"], wait["line"][1:5]))
                self.pending = gear, counts[gear]
                frames = [(gx - 4, gy - 4, gw + 8, gh + 8, "ai", ""), (x - 4, y - 4, w + 8, h + 8, "ai", "PUT HERE")]
                self.last = plan.round, tuple(known or items or ()), frames, gear, urgent, wait["line"][2]
                return frames
        # no slot named although the inventory was not fully read (an item or the gear is covered): the frame on screen stays
        return [] if clean else self.kept(plan.round, known or items, lines, waits)

    def kept(self, round_no, slots, lines, waits):
        """The tip of an earlier frame, if the same gear still waits at the same place in the same shop with the same slots."""
        if not self.last or self.asking or self.last[:2] != (round_no, tuple(slots or ())):
            return []
        gear, urgent, place = self.last[3:]
        count = Counter(map(gear_of, waits or ()))[gear]
        here = any(gear_of(w) == gear and w["line"][2] == place for w in waits or ())
        if hovering(lines) and not count:  # the gear's own tooltip covers it while the player is about to socket it
            here, count = True, 1
        if not here or not urgent and self.ignored(gear, count, round_no):
            return []
        self.urgent, self.pending = urgent, (gear, count)
        return self.last[2]


def hovering(lines):
    """The tooltip of a waiting gear is open ("Yerleştirmek için tıklayın", "click to ..."): it covers the gear below it."""
    return any(y > 1150 and x > 1600 and re.search(r"t[iı]?klay|click to|yerle", matcher.norm(text)) for text, x, y, *_ in lines)


def gear_of(wait):
    """Identity of a waiting gear across frames and shops: what it is, not where it sits."""
    return f"{wait['kind']}/{wait['rarity']}/{wait['penalty']}"


@lru_cache(None)
def shown_names():
    return {slug: matcher.fold(SHOWN.get(slug, slug).replace("_", "")) for slug in load_pools()}


def others_panel(hero, lines):
    """A teammate's shop is open: another hero's name is written below. Their gold, items and discount are not ours."""
    mine = hero_slug(hero or "")
    for text, x, y, *_ in lines:
        word = matcher.fold(matcher.norm(text)).replace(" ", "")
        if mine in shown_names() and 1200 < y < 1260 and 700 < x < 1100 and len(word) > 2:
            likes = {slug: SequenceMatcher(None, name, word).ratio() for slug, name in shown_names().items()}
            if max(likes.values()) > .8 and likes[mine] < .7:
                return True
    return False


KULIS = matcher.fold("kulis"), matcher.fold("backstage")  # Turkish and English client


def backstage(lines):
    """The shop is closed but we are backstage: show no frame during combat."""
    return any(y < 70 and 1150 < x < 1350 and matcher.fold(matcher.norm(text)) in KULIS for text, x, y, *_ in lines)
