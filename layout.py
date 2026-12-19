"""How many columns does the shop have and how far is it shifted on screen?

The fourth column is an account upgrade ("Extra Shop Slot"; 48% of players lack it), and the Temperance card adds two more
columns. The panel is centered on screen, so when the column count changes everything shifts sideways at once. All the code is
written for the 4-column layout: lines read from the screen and the image are first moved there, and moved back when frames
are drawn. The bottom bar, act name, "craftable" line and popup windows do not shift.
Measured on 501 shop frames from three players with 3 columns.
"""
import re
from collections import Counter

import matcher
import shopgen

STEP = 403.5        # between two columns
PANEL = 1900        # left edge of the right panel in the 4-column layout
TOP, CRAFT, BOTTOM = 130, 1050, 1135  # the panel body; below CRAFT only the right panel (lives) shifts
HEADS = {"limitedtimeoffer": (2089, 300, 560), "lives": (2088, 930, 1000), "augments": (2078, 140, 190)}  # center x, y range
MOST = 6
columns = 4         # last seen; tied to the account, constant throughout the match


def count(lines):
    """Number of columns on screen; None if the shop is not visible."""
    votes, odd = Counter(), Counter()
    for text, x, y, w, _ in lines:
        word, middle = re.sub(r"[^a-z]", "", text.lower()), x + w / 2
        if word in HEADS and HEADS[word][1] < y < HEADS[word][2]:
            moved = (middle - HEADS[word][0]) / (STEP / 2)
            if abs(moved - round(moved)) < .2 and 3 <= 4 + round(moved) <= MOST:
                votes[4 + round(moved)] += 1
        elif 325 < y < 355 and "tal" in text.lower():
            odd[100 < (middle - matcher.CENTERS[0]) % STEP < 300] += 1
    if votes:
        return votes.most_common(1)[0][0]
    if odd:  # right panel is covered: the column positions only tell odd from even
        return columns if odd[columns % 2 == 1] >= odd[columns % 2 == 0] else 7 - columns if columns in (3, 4) else columns
    return None


def learn(lines):
    """Learns the column count and returns how far the lines must move right (0 with 4 columns)."""
    global columns
    seen = None if matcher.choice_screen(lines) else count(lines)
    if seen is None:
        return 0
    if seen != columns:
        columns = shopgen.SLOTS = seen
        matcher.COLUMN_CENTERS[:] = [matcher.CENTERS[-1] - STEP * n for n in reversed(range(seen))] if seen != 4 else matcher.CENTERS
    return (4 - columns) * STEP / 2


def body(x, y, edge=PANEL):
    return TOP < y < CRAFT or CRAFT <= y < BOTTOM and x > edge


def move(lines, shift):
    return [(text, x + shift, y, w, h) if body(x, y, PANEL - shift) else (text, x, y, w, h) for text, x, y, w, h in lines] if shift else lines


def move_image(image, shift):
    """Places that look at color (pin, hearts) should see the same layout too."""
    if not shift:
        return image
    scale = image.height / 1440
    out, (top, craft, bottom, edge, dx) = image.copy(), (round(v * scale) for v in (TOP, CRAFT, BOTTOM, PANEL, shift))
    out.paste((0, 0, 0), (0, top, image.width, craft))
    out.paste(image.crop((0, top, image.width, craft)), (dx, top))
    out.paste(image.crop((edge - dx, craft, image.width, bottom)), (edge, craft))
    return out


def back(frames, shift):
    """Frames back to their real place on screen."""
    return [(x - shift, y, w, h, *rest) if shift and body(x + w / 2, y + h / 2) else (x, y, w, h, *rest) for x, y, w, h, *rest in frames]
