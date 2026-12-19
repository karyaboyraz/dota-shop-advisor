"""The match's money rules. Source: gamedata/dark_carnival_game_mode.vdata and the 16 Dec 2026 recordings."""
import re

# The shop opens BEFORE the round it shows. round: 1-1=1 .. 1-final=4, sideshow=5, 2-1=6 .. 3-1=11, final=14
LAST = 14
BASE_REROLL = {1: 50, 2: 125, 3: 200}
REROLL_DISCOUNT = .95  # the player's account upgrade; all six prices 118,137,209,237,275,323 match
# gold earned between shop n and n+1: median of 346 matches on difficulty 5 (quartiles ±10%; same on difficulties 3-8).
# 4+5 and 9+10 were measured together (no shop in the sideshow); their shares come from our own matches
INCOME = {1: 1050, 2: 1370, 3: 1650, 4: 2000, 5: 3300, 6: 2420, 7: 2800, 8: 3150, 9: 3350, 10: 3500, 11: 3750, 12: 4100, 13: 5000}
SHOPS = [n for n in range(1, LAST + 1) if n not in (5, 10)]


def round_of(lines):
    """"SIRADAKİ: SAHNE 2-3" -> 8; None if unreadable. OCR can garble letters ("STRADAKi: SAHNF 1-3"), the number is enough.
    OCR can split the line ("UP NEXT: STAG" + ": FINALE"): parts on the same row are read together."""
    row = sorted((o for o in lines if 70 < o[2] < 130 and 1000 < o[1] + o[3] / 2 < 1560), key=lambda o: o[1])
    for text in dict.fromkeys(["".join(o[0] for o in row), *(o[0] for o in row)]):
        text = text.upper().replace(" ", "")
        hit = re.search(r"([123])[-:]([1-9F])", text)  # no round 0: "2-0" came from a title half under a tooltip
        if hit and (len(text) > 7 or hit[2] == "F"):
            return (int(hit[1]) - 1) * 5 + (4 if hit[2] == "F" else min(4, int(hit[2])))
        lost = re.search(r"(?:HN|TA[GC]).{0,2}([123])([-:])$", text)  # "SAHNE 3-": OCR drops the thin "1"; "STAGE 2:" + FINALE
        if lost:
            return (int(lost[1]) - 1) * 5 + (4 if lost[2] == ":" else 1)
        if "YAN" in text or "SIDES" in text:
            return 10 if "2" in text else 5
        # the last round has no number: "Grand Finale", "Büyük Final". "FINALE" alone is not enough: "STAGE 1: FINALE" can lose its 1
        if re.search(r"[GC]RAN|B.{0,3}Y.{0,3}K.{0,2}F", text) or re.search(r"RADAK.{0,3}:.{5}", text) and not re.search(
                r"SA|HN|YA|F.{0,2}NAL", text):
            return LAST
    return None


def act_of(round_no):
    return 1 if round_no <= 5 else 2 if round_no <= 10 else 3


def income(round_no):
    """Expected gold until the next shop (the sideshow is not a shop)."""
    return sum(INCOME.get(n, 0) for n in ((round_no, round_no + 1) if round_no in (4, 9) else (round_no,)))


def reroll_price(round_no, paid):
    """paid: number of paid rerolls made during the match; not reset when the round changes."""
    return int(REROLL_DISCOUNT * (BASE_REROLL[act_of(round_no)] + 15 * paid + 5 * paid * paid))


def paid_rerolls(round_no, price):
    """Number of paid rerolls made, from the price on screen."""
    return min(range(20), key=lambda n: abs(reroll_price(round_no, n) - price))
