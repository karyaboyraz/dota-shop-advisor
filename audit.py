"""Audit of every decision: guard() in code, instantly; verify() with Sonnet, in the background."""
import json
import re
import urllib.request

import brain
import matcher
import planner
import reader
from gamedata import hero_slug

MAX_PER_HOUR = 25  # keeps the optional AI check cheap

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["verdict", "better", "reason"],
    "properties": {
        "verdict": {"type": "string", "enum": ["right", "acceptable", "wrong"]},
        "better": {"type": ["string", "null"]},
        "reason": {"type": "string"},
    },
}

SYSTEM = """You audit one suggestion made by a rule-based shop advisor for the Dota 2 co-op PvE mode
"Midway of Madness". First look at the screenshot yourself: hearts in the LIVES panel (dim
hearts with "AT MAX LIVES" mean full; a hollow dark heart with "+1" beside it is a MISSING
life, so three hollow hearts = 0 lives; data.lives_read is measured from pixels), gold, owned items, pinned (purple) columns, prices,
augments, red penalties. Decide what a strong player would do first. Then judge data.suggestion:
right = the same or an equally good first move; acceptable = fine but something is clearly
better; wrong = a mistake (unaffordable, already owned, not for sale, life bought at full lives,
no life at zero lives in act 3; earlier a life is never urgent, ignores a pinned item that can be finished, wastes the gold, scattered
component). "FINISH" means buying the whole column item with one click. "BUY → X" means buying
that component towards X. Verify every number on the screenshot; do not trust the data blindly
and do not be polite. better = the exact on-screen name of the better first move, or null.
reason: at most 20 words."""


def guard(catalog, hero, move, lines, gold, owned, lives):
    """Can the decision be shown? The explanation if there is a problem, else None. Reads independently of the planner."""
    kind, line, _ = move
    if kind == "choice":
        return None if matcher.choice_screen(lines) else "not a choice screen"
    if gold is None:
        return "gold unknown"
    if kind == "life":
        price = reader.read_life(lines, [])["price"] or 680  # if unreadable, the discounted price of the most expensive difficulty
        return None if lives in (0, 1, 2) and gold >= price else "lives are full or not enough gold"
    if kind == "craft":
        craft = next((p for _, p, o in matcher.craftable(catalog, lines, owned, planner.craft_pool(catalog, hero)) if o == line), None)
        return None if craft is not None and craft <= gold else "cannot afford the combine"
    if kind in ("save", "pin", "sell", "swap"):  # costs no gold
        return None
    if kind == "reroll":
        # if unreadable on the button, the planner's formula; in act 1 the price is two digits (47)
        price = next((int(re.sub(r"\D", "", n)) for text in (line[0], move[2]) for n in re.findall(r"\d[\d.,]*\d", text)[-1:]), None)
        return None if "fre" in line[0].lower() or price and price <= gold else "cannot afford the reroll"
    columns = matcher.columns(catalog, lines)
    if kind == "finish":
        total = next((t for _, title, t in columns + matcher.ready_columns(catalog, lines, owned) if title == line), None)
        return None if total is not None and total <= gold else "cannot afford the column total"
    top = max((title[2] for _, title, _ in columns), default=0)
    if line[2] < top:
        return "not a shop card"
    key = next((k for k, o in matcher.find_items(catalog, lines, hero) if o == line), None)
    price = matcher.screen_price(line, lines)
    if price is None and line[1] > 1900:
        price = next((n for o in sorted(lines, key=lambda o: o[2])
                      if 60 < o[2] - line[2] < 190 and abs(o[1] - line[1]) < 200
                      for n in [planner.number(o[0])] if n), None)
    if price is None and line[1] > 1900 and key:  # a limited time offer is always discounted; the price text can drop out of OCR
        price = int(catalog.items[key]["cost"] * (1 - reader.ACCOUNT["sale"] / 100))
    if price is not None and price > gold:
        return f"price {price}, gold {gold}"
    if price is None:  # if unreadable, safe only if the whole column fits the gold
        near = [t for _, title, t in columns if abs(title[1] + title[3] / 2 - line[1]) < 220]
        if not near or min(near) > gold:
            return "price not readable"
    if key and key in owned and "owned" in " ".join(
            o[0].lower() for o in lines if 0 < o[2] - line[2] < 45 and abs(o[1] - line[1]) < 120):
        return "already owned"
    return None


def context(catalog, state, move, focus, lines, difficulty, lives):
    return {
        "hero": hero_slug(state.hero), "difficulty": difficulty, "gold": state.gold, "lives_read": lives,
        "owned_items": [catalog.items.get(k, {}).get("name", k) for k in state.items],
        "suggestion": {"action": move[0], "target_text": move[1][0], "label": move[2], "current_goal": focus},
        "cards_read": [{"name": catalog.items[c["key"]]["name"], "price": c["price"], "penalty": c["penalty"]}
                       for c in planner.parse(catalog, state.hero, lines)],
        "columns_read": [{"name": catalog.items[k]["name"], "total": t} for k, _, t in matcher.columns(catalog, lines)],
        "community_build": {k: v for k, v in (brain.load_builds(state.hero) or {}).items()
                            if k in ("items", "augments", "souvenirs", "avoid")},
        "souvenir_wins": brain.souvenir_wins(state.hero, lines) if matcher.choice_screen(lines) else None,
    }


def verify(image, data, timeout=60):
    body = brain.build_request(image, data)
    body["user"] = "dota-shop-advisor-audit"
    body["messages"][0]["content"] = SYSTEM + "\n\n" + brain.general_rules()
    body["response_format"]["json_schema"] = {"name": "audit", "strict": True, "schema": SCHEMA}
    key = brain.KEY.read_text(encoding="utf-8-sig").strip()
    request = urllib.request.Request(brain.address(), data=json.dumps(body).encode(), headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        content = json.load(response)["choices"][0]["message"]["content"]
    answer = json.loads(content[content.index("{"):content.rindex("}") + 1])
    target = data["suggestion"]
    if answer["verdict"] == "wrong" and answer["better"] and same_move(answer["better"], target):
        answer["verdict"] = "right"  # says "wrong" yet suggests the same move: not an objection
    return answer


def same_move(better, target):
    """"LIVES +1 (800)" and "LIFE FIRST" are the same move."""
    better, shown = matcher.norm(better), [matcher.norm(target[k]) for k in ("target_text", "label")]
    return any(better in text for text in shown) or "live" in better and any("live" in text for text in shown)
