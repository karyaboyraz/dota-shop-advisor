"""Windows overlay. F5: reset the target, F6: ask Sonnet, F7: change hero, F8: show/hide the reasoning,
F9: save the screen and the read text, F10: close the overlay.
"Do not suggest" button under the advice: left click = this match, right click = always; click a listed item to allow it again.
Delete with the cursor on any item in the shop does the same for that item (Shift+Delete: always)."""
if __name__ == "__main__":  # if the game was patched, refresh the files before the modules that read them
    import patches
    patches.quietly()
import argparse
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path

import mss
import mss.windows.gdi
import winocr
from PIL import Image, ImageOps

import advisor
import audit
import bag
import brain
import economy
import gsi
import heropick
import layout
import matcher
import patches
import planner
import reader
import recorder
import skills
import skip
import usage
import words
from gamedata import Catalog, hero_slug

RUN = Path(__file__).parent / "run"
user32 = ctypes.windll.user32
# CAPTUREBLT causes stutter and cursor flicker in the game; we do not want our own layer captured anyway.
mss.windows.gdi.CAPTUREBLT = 0
INTERVAL, FAST = 0.35, 0.12  # seconds between two screen reads: in combat / with the shop open
OPENING, COVERED = 1.4, .4  # seconds: longest silence on a half-read shop: opening animation / tooltip over a column
WIDTH, HEIGHT = 2560, 1440  # all measures are based on this; any other resolution is converted to it first


def pressed(vk):
    return bool(user32.GetAsyncKeyState(vk) & 1)


def dota_window():
    hwnd = user32.FindWindowW(None, "Dota 2")
    return hwnd if hwnd and user32.GetForegroundWindow() == hwnd else None


def alone():
    """False if another copy is already running: two copies would share the game data and draw two different frames."""
    for _ in range(15):  # after a patch the old copy starts the new one and needs a moment to close
        handle = ctypes.windll.kernel32.CreateMutexW(None, False, "DotaShopAdvisor")
        if ctypes.windll.kernel32.GetLastError() != 183:
            return handle
        ctypes.windll.kernel32.CloseHandle(handle)
        time.sleep(.2)
    return False


def restart_if_patched():
    """Dota was just opened. The overlay can stay open for days: if a patch arrived meanwhile, start over with the new files."""
    if patches.waiting():
        subprocess.Popen([sys.executable, *sys.argv], cwd=Path(__file__).parent)
        os._exit(0)


def client_area(hwnd):
    rect = (ctypes.c_long * 4)()
    origin = (ctypes.c_long * 2)(0, 0)
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    return origin[0], origin[1], rect[2], rect[3]


def capture(area, sct, upto=HEIGHT):
    """upto: if only the top part of the screen is needed, its lower bound in 1440p units."""
    left, top, width, height = area
    shot = sct.grab({"left": left, "top": top, "width": width, "height": round(height * upto / HEIGHT)})
    image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    if height and height != HEIGHT:
        image = image.resize((round(width * HEIGHT / height), upto), Image.LANCZOS)
    if not height or image.width == WIDTH:
        return image
    page = Image.new("RGB", (WIDTH, image.height))  # non-16:9 screen: the UI is centered (no sample at hand, untested)
    page.paste(image, ((WIDTH - image.width) // 2, 0))
    return page


BAND = (285, 535)  # the TOTAL line, "choose your" and the NPC name are always in this band


def awake(lines):
    """Shop, choice panel or backstage: a screen worth a full read."""
    return matcher.screen_relevant(lines) or bag.backstage(lines)


def glance(image):
    """Cheap look during combat: two strips instead of the full screen (27 ms; full read 101 ms). It missed none of 359 recorded screens."""
    strip = Image.new("RGB", (image.width, 80 + BAND[1] - BAND[0]))
    strip.paste(image.crop((900, 0, 1660, 80)), (0, 0))
    strip.paste(image.crop((0, BAND[0], image.width, BAND[1])), (0, 80))
    return [(text, x + 900, y, w, h) if y < 80 else (text, x, y + BAND[0] - 80, w, h) for text, x, y, w, h in ocr_lines(strip)]


def on_screen(frames, area):
    """Frames in 1440p coordinates -> real window pixels."""
    if not area or tuple(area[2:]) == (WIDTH, HEIGHT) or not area[3]:
        return frames
    scale = area[3] / HEIGHT
    side = (WIDTH - round(area[2] / scale)) // 2
    return [((x - side) * scale, *(v * scale for v in (y, w, h)), *rest) for x, y, w, h, *rest in frames]


def ocr_lines(image):
    lines = []
    for line in winocr.recognize_pil_sync(image, "en")["lines"]:
        boxes = [w["bounding_rect"] for w in line["words"]]
        x, y = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
        lines.append((matcher.tidy(line["text"]), x, y,
                      max(b["x"] + b["width"] for b in boxes) - x,
                      max(b["y"] + b["height"] for b in boxes) - y))
    return lines


def reread(image, box, grow=3, flip=False):
    """Enlarges a small crop and reads it again. Windows OCR finds no line in a narrow strip: padding is added around it.
    flip: thin text on a dark background is inverted (the number of "SPELL AMPLIFICATION: -2%" is only read this way)."""
    scale = image.height / 1440
    crop = image.crop(tuple(int(v * scale) for v in box))
    crop = crop.resize((crop.width * grow, crop.height * grow), Image.LANCZOS)
    if flip:
        crop = ImageOps.invert(ImageOps.autocontrast(crop.convert("L"), cutoff=1)).convert("RGB")
    pad = Image.new("RGB", (crop.width + 120, crop.height + 120), crop.getpixel((2, 2)))
    pad.paste(crop, (60, 60))
    return " ".join(line[0] for line in ocr_lines(pad))


TITLE = (1100, 84, 1460, 118)  # "SIRADAKİ: SAHNE 2-3" ("next: act 2-3")


def refine(catalog, hero, image, lines):
    """Rereads text OCR skipped from enlarged small crops: round title, number of a percentage penalty, card name and price."""
    if not matcher.screen_relevant(lines) or matcher.choice_screen(lines):
        return lines
    title = [o for o in lines if TITLE[1] - 4 < o[2] < TITLE[3] and 1000 < o[1] + o[3] / 2 < 1560]
    if economy.round_of(lines) is None or title and title[-1][0].strip()[-1:] in "-:":
        # one enlargement is not enough: 18 Dec, "SAHNE 2-2" came back as "SAI-INEO-2" at 3x for a whole shop and the round stayed 6;
        # inverted at 4x and plain at 2x both read it
        for grow, flip in ((3, False), (4, True), (2, False)):
            row = (reread(image, TITLE, grow, flip), 1180.0, 95.0, 200.0, 15.0)
            if economy.round_of([row]):
                lines = [o for o in lines if o not in title] + [row]
                break
    scale, extra = image.height / 1440, []
    for n, (text, x, y, w, h) in enumerate(lines):
        if 440 < y < 1060 and re.match(r"(SHOP ITEM COST|SPELL AMPLIFICATION)\W*$", text):
            number = re.search(r"[-+–—]\s?([1-4])\s?[%0o/]", reread(image, (x - 6, y - 7, x + w + 70, y + h + 8), 2, True)[12:])
            if number:
                lines[n] = (f"{text.rstrip(' :.')}: {'+' if text[1] == 'H' else '-'}{number[1]}%", x, y, w + 30, h)
        elif 1195 < x < 1275 and 1160 < y < 1195 and re.search(r"[^\W\d]{5}", text) and not re.search(r"\d{2}|fre", text.lower()) \
                and not any(1390 < o[1] < 1480 and abs(o[2] - y) < 8 and re.search(r"\d{2}", o[0]) for o in lines):
            price = re.search(r"(\d{1,2}[.,]\d{3}|\d{2,4})\D{0,3}$", reread(image, (x - 15, y - 17, x + 270, y + 28)))  # reroll button
            price = price and int(re.sub(r"\D", "", price[1]))
            price = next((p for p in (price, price // 10) if reader.reroll_rates(p)), None) if price else None  # "2379": 9 is the gold icon
            if price:
                lines[n] = (f"{text} {price}", x, y, 245.0, h)
    for _, x, y, _, _ in matcher.unnamed(lines):
        text = reread(image, (x - 6, y - 36, x + 230, y - 4))
        if re.search("[A-Za-z]{4}", text):
            extra.append((text, x, y - 26 * scale, 150 * scale, 16 * scale))
    for _, x, y, _, _ in matcher.unpriced(catalog, hero, lines):
        text = reread(image, (x - 6, y + 16, x + 144, y + 50))
        # "1@000" and "19000" are not prices: a wrong number also wiped out the right one that the total could have given
        if text and (not re.search(r"\d", text) or re.search(r"\d{1,2}[.,]\d{3}|(?<![\d@])\d{3}(?!\d)", text)):
            extra.append((text, x, y + 26 * scale, 90 * scale, 15 * scale))
    return lines + extra


PARKED = "1x1+-32000+-32000"
CLEAR = "#010203"  # this color is drawn fully transparent
COLORS = {"best": "#3dff6e", "ok": "#ffd23d", "part": "#ff9a3d", "no": "#8a8a8a", "augment": "#c77dff", "ai": "#29e6ff", "pin": "#ff4fd8"}


def click_through(window):
    """Clicks pass through to the game, no focus is taken, our own drawing stays out of OCR."""
    window.update_idletasks()
    hwnd = user32.GetParent(window.winfo_id())
    style = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)
    user32.SetWindowDisplayAffinity(hwnd, 0x11)


def highlight_layer(root):
    window = tk.Toplevel(root)
    window.overrideredirect(True)
    window.attributes("-topmost", True, "-transparentcolor", CLEAR)
    canvas = tk.Canvas(window, bg=CLEAR, highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    click_through(window)
    window.geometry(PARKED)  # a full-screen transparent window should not sit over the game for nothing
    return window, canvas


def same_frames(old, new, slack=6):
    """The OCR box moves a few pixels on every read: the same mark should not be redrawn and flicker."""
    return bool(old) and old[0] == new[0] and len(old[1]) == len(new[1]) and all(
        a[4:] == b[4:] and all(abs(p - q) <= slack for p, q in zip(a[:4], b[:4])) for a, b in zip(old[1], new[1]))


def draw_frames(window, canvas, area, frames):
    """area: the game's client area (x, y, width, height); clear if None."""
    drawn = (area, tuple(frames))
    if same_frames(getattr(canvas, "drawn", None), drawn):
        return
    canvas.drawn = drawn
    canvas.delete("all")
    if not area or not frames:
        window.geometry(PARKED)
        return
    window.geometry("{2}x{3}+{0}+{1}".format(*area))
    for x, y, w, h, kind, *word in frames:
        if word and word[0].endswith(" ?"):
            kind = "part"  # the audit objected: orange
        canvas.create_rectangle(x, y, x + w, y + h, outline=COLORS[kind], width=6)
        canvas.create_text(x, y - 4, text=words.say(word[0] if word else "BUY"), anchor="sw", fill=COLORS[kind],
                           font=("Segoe UI", 14, "bold"))


def suggested(catalog, lines, move):
    """The item a move is about, or None (life, reroll, save gold, augment)."""
    if not move or move[2].startswith("UNPIN") or move[0] == "swap":
        return None
    names = {matcher.norm(item["name"]): key for key, item in catalog.items.items() if not item["recipe"]}
    word = move[2].rstrip(" ?✓")
    if "→" in word:
        return names.get(matcher.norm(word.split("→", 1)[1]))
    if move[0] not in ("buy", "pin"):
        return None
    found = matcher.find_items(catalog, lines, "") if move[1] in lines else []
    key = next((key for key, line in found if line == move[1]), None) or names.get(matcher.norm(move[1][0]))
    return key if key in catalog.items else None


class SkipPanel:
    """The only window of ours that takes clicks; it never takes the focus from the game and is not captured."""

    def __init__(self, root, asked):
        self.asked, self.shown = asked, None
        self.window = tk.Toplevel(root)
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True, "-alpha", 0.92)
        self.window.configure(bg="#14110f")
        self.window.update_idletasks()
        hwnd = user32.GetParent(self.window.winfo_id())
        user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x80000 | 0x80 | 0x08000000)
        user32.SetWindowDisplayAffinity(hwnd, 0x11)
        self.window.geometry(PARKED)

    def button(self, text, color, **clicks):
        label = tk.Label(self.window, text=text, font=("Segoe UI", 11), fg=color, bg="#14110f", padx=10, pady=5,
                         anchor="w", cursor="hand2")
        label.pack(fill="x")
        for event, action in clicks.items():
            label.bind("<Button-1>" if event == "left" else "<Button-3>", lambda _, action=action: self.clicked(action))

    def clicked(self, action):
        self.asked.put(action)
        game = user32.FindWindowW(None, "Dota 2")
        if game:
            user32.SetForegroundWindow(game)  # in case the click took the focus from the game

    def show(self, area, offer, skipped):
        """offer: (key, name) of the current advice or None; skipped: [(key, name, always)]."""
        drawn = (tuple(area or ()), offer, tuple(skipped))
        if drawn == self.shown:
            return
        self.shown = drawn
        for child in self.window.winfo_children():
            child.destroy()
        if not area or not (offer or skipped):
            self.window.geometry(PARKED)
            return
        if offer:
            key, name = offer
            self.button(words.say(f"NO: {name}"), "#ff6b6b", left=("add", key, False), right=("add", key, True))
            self.button(words.say("left click = this match, right click = always"), "#8a8a8a")
        for key, name, always in skipped:
            self.button(f"↺ {name}" + (" ∞" if always else ""), "#8a8a8a", left=("remove", key, False))
        self.window.geometry("")
        self.window.update_idletasks()
        # below the shop, left of the hero portrait: the only free spot (seen on a recorded screen)
        self.window.geometry(f"+{area[0] + round(area[2] * .13)}+{area[1] + round(area[3] * .84)}")


def cursor_at(area, shift):
    """Mouse position in the coordinates the lines are in (1440p, 4-column layout)."""
    point = (ctypes.c_long * 2)()
    if not area or not area[3] or not user32.GetCursorPos(ctypes.byref(point)):
        return None
    scale = area[3] / HEIGHT
    x, y = (point[0] - area[0]) / scale + (WIDTH - round(area[2] / scale)) // 2, (point[1] - area[1]) / scale
    return layout.move([("", x, y, 0, 0)], shift)[0][1:3]


def ai_layer(answer, lines, gold):
    """Sonnet answer -> (single-frame list, detail text). The text shows only with F8."""
    if not answer["shop_open"]:
        return [], ""
    gold = answer.get("gold") if gold is None else gold
    picks = matcher.check_picks(answer["picks"], gold, lines)
    detail = "\n".join(f"{p['label']}: {p['reason']}" for p in picks if p["action"] == "buy")
    frames = []
    target = matcher.single_target(picks, answer["reroll"], lines)
    pin = matcher.find_label(answer.get("pin") or "", lines)
    for found, kind in ((target, "ai"), ((pin, "PIN") if pin else None, "pin")):
        if found:
            line, word = found
            frames.append((line[1] - 16, line[2] - 16, line[3] + 32, line[4] + 32, kind, word))
    if answer.get("focus") and not matcher.choice_screen(lines):
        detail = words.say(f"Target: {answer['focus']}\n{detail}")
    return frames, detail


def move_frame(move):
    """Planner move -> frame."""
    kind, (_, x, y, w, h), word = move
    if kind == "life":
        return x - 180, y - 10, w + 360, h + 170, "best", word
    if kind == "pin":  # title + the pin below it
        return x - 20, y - 12, w + 40, h + 70, "pin", word
    if kind == "save":  # gold counter
        return x - 14, y - 12, max(w, 110) + 28, h + 24, "pin", word
    if kind == "craft":  # box on the "craftable" line: the icon is left of the price
        return x - 112, y - 30, 218, 76, "best", word
    if kind == "finish":  # title + the clickable icon below it
        return x + w / 2 - 130, y - 14, 260, 215, "best", word
    return x - 16, y - 16, w + 32, h + 32, "best", word


def consult(mind, catalog, state, image, lines, difficulty, force, ask):
    """Asks Sonnet if the shop is visible (or on F6); returns the current answer."""
    offered = matcher.find_items(catalog, lines, state.hero)
    augments = matcher.find_augments(catalog, state.hero, lines)
    bucket = None if state.gold is None or matcher.choice_screen(lines) else state.gold // 250
    signature = (state.hero, bucket, tuple(sorted({k for k, _ in offered})),
                 tuple(sorted(a["key"] for a, _ in augments)), matcher.choice_titles(catalog, lines))
    if force or (ask and matcher.shop_visible(offered, lines)):
        rows = advisor.rank_items(catalog, [k for k, _ in offered], state.hero, state.gold, state.items)
        mind.consider(signature, image, {
            "hero": hero_slug(state.hero) or "identify from screen", "difficulty": difficulty, "gold": state.gold,
            "owned_items": [catalog.items.get(k, {}).get("name", k) for k in state.items],
            "screen_text": [line[0] for line in lines][:120],
            "local_ranking_naive": [{"name": r["name"], "cost": r["cost"]} for r in rows[:6]],
            "community_build": brain.load_builds(state.hero),
            "souvenir_wins": brain.souvenir_wins(state.hero, lines) if matcher.choice_screen(lines) else None,
            "hero_item_pool": [catalog.items[k]["name"] for k in
                               catalog.pools.get(hero_slug(state.hero), []) if k in catalog.items],
            "item_facts": {catalog.items[k]["name"]: {"base_cost": catalog.items[k]["cost"],
                           "stats": catalog.items[k]["stats"]} for k, _ in offered},
            "augment_facts": [{"ability": a["name"], "effects": a["values"]} for a, _ in augments],
        }, force)
    return mind.current(signature)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hero", default="", help="hero when the game sends no data, e.g. hoodwink")
    parser.add_argument("--gold", type=int)
    parser.add_argument("--difficulty", default="Puppet King")
    parser.add_argument("--no-ai", action="store_true", help="never ask the AI model")
    parser.add_argument("--ai-check", action="store_true", help="also ask the AI model about every move")
    parser.add_argument("--no-record", action="store_true", help="do not save shop screens to run/dataset")
    args = parser.parse_args()

    running = alone()
    if not running:
        return
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    kernel32 = ctypes.windll.kernel32
    kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x4000)  # priority below the game
    catalog, state, outbox = Catalog(), gsi.State(), queue.Queue()
    state.hero, state.gold = args.hero, args.gold
    # off unless asked for: measured against blind judges its "wrong" was right in 1 of 20 cases
    checker = None if args.no_ai or not args.ai_check or not brain.enabled() else brain.Brain(
        audit.verify, tag="audit", limit=audit.MAX_PER_HOUR, gap=5)
    mind = None if args.no_ai or not brain.enabled() else brain.Brain()
    gsi.serve(state)
    usage.quietly()
    heroes = [k for k in advisor.PROFILES if not k.startswith("_")]

    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True, "-alpha", 0.9)
    root.geometry("+20+140")
    label = tk.Label(root, text="Shop Advisor", justify="left", anchor="nw",
                     font=("Segoe UI", 11), fg="#f2e9d8", bg="#14110f", padx=12, pady=10, wraplength=420)
    label.pack()
    click_through(root)
    layer, canvas = highlight_layer(root)
    asked = queue.Queue()  # clicks on the panel: (add | remove, item key, always)
    panel = SkipPanel(root, asked)

    details = [False]  # F8: show the reasoning
    root.attributes("-alpha", 0.0)

    def worker():
        with mss.mss() as sct:
            lines, raw, image, shown, seen, opened, area, shift, running, chosen = [], [], None, None, None, None, None, 0, True, 0
            book, plan = recorder.Recorder(), planner.Planner(RUN / "focus.json")
            pouch = bag.Bag(RUN / "sockets.json")
            learn = skills.Skills(RUN / "skills.log")
            skips = skip.Skips(RUN / "skip.json")
            wins = heropick.Finished(RUN / "finished.json")
            offer = None
            while True:
                # the keys are the player's: they count only while Dota is in front (F10 closes the overlay anywhere)
                force, reset, save, other = (pressed(key) and bool(dota_window()) for key in (0x75, 0x74, 0x78, 0x76))
                while not asked.empty():
                    action, key, always = asked.get()
                    if action == "add":
                        skips.add(key, always)
                        offer = None
                        if plan.focus == key:
                            plan.aim_at(None)
                    else:
                        skips.remove(key)
                if pressed(0x2E) and dota_window() and lines:  # Delete over an item: do not suggest it
                    point = cursor_at(client_area(dota_window()), shift)
                    key = point and skip.under(point, matcher.find_items(catalog, lines, state.hero),
                                               [(k, title) for k, title, _ in matcher.columns(catalog, lines)])
                    if key:
                        skips.add(key, bool(user32.GetAsyncKeyState(0x10) & 0x8000))
                        offer = None
                        if plan.focus == key:
                            plan.aim_at(None)
                if reset:
                    plan.focus = None
                if other:
                    chosen = time.monotonic() + 4
                    index = heroes.index(hero_slug(state.hero)) if hero_slug(state.hero) in heroes else -1
                    state.hero = heroes[(index + 1) % len(heroes)]
                try:
                    if running != bool(user32.FindWindowW(None, "Dota 2")):
                        running = not running
                        if running:
                            restart_if_patched()
                    game = dota_window()
                    area = client_area(game) if game else None
                    wins.watch(state.raw)
                    if area and heropick.choosing(state.raw):
                        hero = heropick.best(capture(area, sct), wins.heroes)
                        wins.note(state.raw, hero and hero[0])
                        if hero:
                            x, y, w, h = hero[1]
                            outbox.put(("", area, on_screen([(x - 5, y - 5, w + 10, h + 10, "best", "PICK")], area), None, []))
                            time.sleep(INTERVAL)
                            continue
                    if not area:
                        lines, raw, seen = [], [], None
                    elif not (awake(lines) or save or force or mind and mind.asked_by_hand
                              or awake(glance(capture(area, sct, BAND[1])))):
                        lines, raw, seen = [], [], None
                    else:
                        image = capture(area, sct)
                        thumb = image.resize((160, 90)).tobytes()
                        if thumb != seen or save or force:
                            raw, seen = ocr_lines(image), thumb
                            shift = layout.learn(raw)  # a 3-column shop is moved to the 4-column layout
                            lines = refine(catalog, state.hero, layout.move_image(image, shift), layout.move(raw, shift))
                            words.listen(raw)
                        shown = layout.move_image(image, shift)
                        if save:
                            RUN.mkdir(exist_ok=True)
                            stamp = time.strftime("%H%M%S")
                            image.save(RUN / f"{stamp}.png")
                            (RUN / f"{stamp}.json").write_text(json.dumps(
                                {"lines": raw, "gsi": gsi.impersonal(state.raw)}, ensure_ascii=False), encoding="utf-8")
                    match = (state.raw.get("map") or {}).get("matchid")
                    skips.begin(match)
                    plan.skip = skips.keys
                    if plan.begin(match):
                        pouch.new_match()
                        if mind:
                            mind.hero = mind.focus = mind.answer = mind.signature = None
                    if mind:
                        mind.new_hero(state.hero)
                    text, frames, blocked = "", [], []
                    relevant, move = bool(area) and matcher.screen_relevant(lines) and not bag.others_panel(state.hero, lines), None
                    opened = opened if relevant else None
                    if relevant and not state.hero:
                        text = words.say("No hero data yet (is -gamestateintegration set?). Press F7 to choose the hero")
                    elif relevant:
                        lives = matcher.lives_left(shown, lines)
                        pinned = matcher.pin_states(catalog, shown, lines)
                        plan.free, plan.red, plan.deals = pouch.free, pouch.red, pouch.deals
                        plan.slots, plan.gems = pouch.slots, pouch.gems
                        plan.capped = gsi.capped(state.raw)
                        move = plan.decide(catalog, state.hero, lines, state.gold, state.items, lives,
                                           pinned, state.shard)
                        lives = plan.lives if lives is None else lives  # hearts under a tooltip: the count the decision used
                        view = plan.view
                        # while the shop opens, do not decide on a half-read screen; wait briefly
                        half = not matcher.choice_screen(view) and matcher.unread_columns(catalog, view) > 0
                        opened = (opened or time.monotonic()) if half else None
                        wait = half and (COVERED if matcher.settled(catalog, view) else OPENING)
                        problem = move and ("shop still opening" if half and time.monotonic() - opened < wait else audit.guard(
                            catalog, state.hero, move, view, plan.gold, state.items, lives))
                        if problem:
                            blocked.append({"move": [move[0], move[1][0], move[2]], "why": problem})
                            move = None
                        if move and checker:
                            focus_name = catalog.items[plan.focus]["name"] if plan.focus else None
                            mark = (state.hero, plan.gold, tuple(sorted(state.items)), move[0], move[2],
                                    matcher.norm(move[1][0]))
                            if move[0] not in ("reroll", "save"):
                                checker.consider(mark, shown, audit.context(
                                    catalog, state, move, focus_name, view, args.difficulty, lives))
                            opinion = checker.current(mark)
                            if opinion:
                                move = (*move[:2], move[2] + (" ?" if opinion["verdict"] == "wrong" else " ✓"))
                        key = suggested(catalog, view, move)
                        offer = (key, catalog.items[key]["name"]) if key and key not in skips.keys else None
                        if move:
                            frames += layout.back([move_frame(move)], shift)
                        focus = catalog.items[plan.focus]["name"] if plan.focus else None
                        text = words.say(f"Target: {focus or '-'}") if details[0] else ""
                    # augment / tool to socket: in the shop once nothing is left to do there, or backstage while the shop is closed
                    tips = pouch.safe(catalog, state.hero, state.raw, state.items, image, raw, plan, relevant) \
                        if area and (relevant or bag.backstage(lines)) else []
                    if tips and not blocked and (pouch.picking or pouch.asking or pouch.urgent and not matcher.choice_screen(lines) or move is None and not matcher.choice_screen(lines) or move and move[0] == "save"):
                        frames = tips
                        if pouch.urgent:
                            plan.shown.clear()  # a pin suggestion left in the background must not expire unseen
                    elif tips is not None and pouch.asking and relevant:
                        frames = []  # the marked card is paid and covered (18 Dec: "PICK" stayed on it while the game asked for a socket)
                    # Sonnet only on F6 or on a choice screen the local rule does not recognize
                    unknown = relevant and matcher.choice_screen(lines) and not frames and not pouch.asking and not plan.used
                    if mind and area and (force or unknown or mind.asked_by_hand):
                        answer = consult(mind, catalog, state, shown, lines, args.difficulty, force, unknown)
                        # an answer asked by hand stays on screen until the shop changes
                        mind.asked_by_hand = force or (mind.asked_by_hand and (mind.busy or answer is not None))
                        if mind.busy:
                            text = "…"
                        elif answer:
                            ai_frames, detail = ai_layer(skip.allowed(
                                answer, [catalog.items[k]["name"] for k in skips.keys if k in catalog.items]), lines, state.gold)
                            frames = layout.back(ai_frames, shift) or frames
                            text = detail if mind.asked_by_hand or details[0] else text
                        if mind.error:
                            text = mind.error
                    if tips and frames is tips and not (pouch.picking or pouch.asking):
                        pouch.shown(plan.round)  # once it is really on screen, not replaced by an answer asked with F6
                    # a skill point to spend: only while no shop or panel is open and nothing else is framed
                    unit = (state.raw or {}).get("hero") or {}
                    if area and not relevant and not frames and unit.get("alive") is not False and unit.get("level"):
                        frames = learn.look(area, sct, hero_slug(state.hero), pouch.keep.held,
                                            unit["level"] - (unit.get("attributes_level") or 0))
                    if time.monotonic() < chosen:
                        text = hero_slug(state.hero).replace("_", " ").title()
                    if relevant and not args.no_record:
                        book.add(catalog, shown, lines, state, frames, blocked, {
                            "goal": plan.focus, "gold": plan.gold, "round": plan.round, "reroll": plan.chance,
                            "warnings": plan.read and plan.read["warnings"]})
                    if not relevant:
                        offer = None
                    listed = [(k, catalog.items[k]["name"], k in skips.always) for k in sorted(skips.keys) if k in catalog.items]
                    outbox.put((text, area, on_screen(frames, area), offer, listed if relevant else []))
                except Exception as error:  # the overlay must not close; show the error
                    outbox.put((words.say(f"Error: {error!r}"), None, [], None, []))
                time.sleep(FAST if area and matcher.screen_relevant(lines) else INTERVAL)

    visible = [True]

    def pump():
        if pressed(0x79):
            root.destroy()
            return
        if pressed(0x77) and dota_window():
            details[0] = not details[0]
        while not outbox.empty():
            text, area, frames, offer, listed = outbox.get()
            panel.show(area, offer, listed)
            label.config(text=text)
            root.attributes("-alpha", 0.9 if text else 0.0)
            draw_frames(layer, canvas, area, frames)
        root.after(40, pump)

    threading.Thread(target=worker, daemon=True).start()
    pump()
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:  # pythonw has no window: the error should go to a file
        RUN.mkdir(exist_ok=True)
        (RUN / "crash.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise
