"""Optional: a vision model behind an OpenAI-compatible server looks at the shop screenshot and picks what to buy.
Off unless ai.url and litellm.key exist. Asked only when the shop changes, and rarely."""
import base64
import io
import json
import threading
import time
import urllib.request
from pathlib import Path

import words
from gamedata import hero_slug

ROOT = Path(__file__).parent
KEY, ADDRESS = ROOT / "litellm.key", ROOT / "ai.url"  # if neither exists the overlay runs without AI
MIN_GAP = 12          # minimum seconds between two calls
MAX_PER_HOUR = 60

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["shop_open", "gold", "focus", "pin", "picks", "reroll", "summary"],
    "properties": {
        "shop_open": {"type": "boolean"},
        "gold": {"type": ["integer", "null"]},
        "focus": {"type": ["string", "null"]},
        "pin": {"type": ["string", "null"]},
        "reroll": {"type": "boolean"},
        "summary": {"type": "string"},
        "picks": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["label", "price", "action", "reason"],
            "properties": {
                "label": {"type": "string"},
                "price": {"type": ["integer", "null"]},
                "action": {"type": "string", "enum": ["buy", "save", "skip"]},
                "reason": {"type": "string"},
            }}},
    },
}

SYSTEM = """You advise a player in the Dota 2 co-op PvE mode "Midway of Madness".
You get a screenshot plus structured data. Look at the screenshot: shop item cards, their
attached augments, prices, discounts, limited time offer, souvenirs, reroll cost, gold.
Decide what is the most sensible purchase now for this hero, difficulty and gold.
A free choice screen (e.g. "Choose your free souvenir") counts as shop_open=true:
rank the cards, use action buy for the one to take and skip for the others, price 0, and
label = the card title. Choose by what the card ADDS, never by which penalty is smallest:
for each card first estimate its effect in numbers for this hero right now (damage per second
from its text, the hero's attack speed, cooldowns, how often its trigger really happens for a
ranged or melee hero), then subtract the penalty. Penalties here are usually minor next to a
good souvenir. A trigger that needs the hero to take damage is weak on a ranged hero.
"Rare Souvenir Augment" only improves a souvenir already owned: it is worth taking only if
that souvenir is strong on this hero; if you cannot tell, say so and prefer a real souvenir.
data.souvenir_wins = how many of this hero's winning runs ended with each visible souvenir;
small or equal counts are no evidence, so do not claim them as a reason.
If the cards are close, say "close" in the reason instead of sounding certain.
If no shop or choice screen is visible, set shop_open=false and return no picks.
picks: ordered best first, at most 3. label = the item/augment/souvenir name EXACTLY as
written on screen. action: buy (affordable now), save (worth saving for), skip (trap).
Never recommend buying something that costs more than the gold. reroll=true only if
rerolling beats every visible offer. reason and summary: short, in LANGUAGE, concrete.
gold and price: the numbers exactly as shown on screen, null if you cannot read them
(shown price already includes discounts and augment surcharge; prefer it over catalog data).
If data.gold is null, read gold from the screen.
Check every purchasable area: the item columns (components under each target item, with
attached augments and red eldritch penalties), the separate Augments panel on the right,
Limited Time Offer and Lives. The prices of all "buy" picks TOGETHER must fit in the gold;
use "save" for an alternative that does not also fit. If the reroll button says FREE, say so
in summary and set reroll=true when rerolling after the buys costs nothing.
LIVES: look at the hearts in the "Lives" panel and on this player's portrait (top left). In the last
shop buy lives up to 2 before any item, and with 0 lives in act 3 the first pick is the extra
life, label "Lives", with its shown price. Earlier a life never comes before an item.
FOCUS ON ONE ITEM AT A TIME. focus = the single target item being built now; choose it from
community_build items or the items that build into them, not merely what is cheapest to finish. If
data.current_focus is set, keep it until it is owned (change only for a clearly much better
opportunity and say why). Buy its missing components first; prefer finishing an item that can
be completed now. Do not spread gold over components of other items; saving is fine.
An item whose active silences or hurts this hero's abilities is a poor choice.
pin = label of a shop column/offer to lock for the next shop ONLY when it is very important
and cannot be bought now; otherwise null.
Before answering check, in this order: 1) lives (hearts) and stage, 2) gold, 3) which items are already
owned (bottom inventory) and which components each target still misses, 4) every augment and
red penalty text on offers, 5) free rerolls. Recompute the sum of your buy prices.
Do not invent items, prices or effects you cannot see or were not given."""


def load_builds(hero):
    path = ROOT / "builds.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get(hero_slug(hero))


def souvenir_wins(hero, lines):
    """How many times the souvenirs on screen were seen in this hero's winning runs."""
    path = ROOT / "souvenir_counts.json"
    data = json.loads(path.read_text(encoding="utf-8")).get(hero_slug(hero)) if path.exists() else None
    if not data:
        return None
    text = " ".join(line[0].lower().replace("'", "") for line in lines)
    return {"winning_runs": data["runs"], "visible": {
        n: c for n, c in data["souvenirs"].items() if n.lower().replace("'", "") in text}}


def general_rules():
    path = ROOT / "rules.md"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def build_request(image, context):
    image = image.copy()
    image.thumbnail((1920, 1920))  # so small text (augment, penalty) can be read
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=80)
    data = base64.b64encode(buffer.getvalue()).decode()
    return {
        "model": "claude-sonnet", "user": "dota-shop-advisor", "num_retries": 0,
        "reasoning_effort": "low",
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "advice", "strict": True, "schema": SCHEMA}},
        "messages": [
            {"role": "system", "content": SYSTEM.replace("LANGUAGE", words.language()) + "\n\n" + general_rules()},
            {"role": "user", "content": [
                {"type": "text", "text": json.dumps(context, ensure_ascii=False)},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}},
            ]},
        ],
    }


def enabled():
    return KEY.exists() and ADDRESS.exists()


def address():
    return ADDRESS.read_text(encoding="utf-8-sig").strip()


def ask(image, context, timeout=90):
    key = KEY.read_text(encoding="utf-8-sig").strip()
    request = urllib.request.Request(
        address(), data=json.dumps(build_request(image, context)).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        content = json.load(response)["choices"][0]["message"]["content"]
    return json.loads(content[content.index("{"):content.rindex("}") + 1])


class Brain:
    """A single call in the background; the result is stored with the shop content it belongs to."""

    def __init__(self, ask_function=ask, clock=time.monotonic, tag="sonnet", limit=MAX_PER_HOUR, gap=MIN_GAP):
        self.tag, self.limit, self.gap = tag, limit, gap
        self.ask, self.clock = ask_function, clock
        self.calls, self.busy = [], False
        self.answer, self.signature, self.error = None, None, ""
        self.previous = None
        self.hero = None
        self.asked_by_hand = False
        pinned = ROOT / "focus.txt"  # manual target: read when the overlay starts
        self.focus = pinned.read_text(encoding="utf-8-sig").strip() or None if pinned.exists() else None

    def new_hero(self, hero):
        """When the hero changes, the previous game's target and answer are invalid."""
        if hero and self.hero and hero != self.hero:
            self.focus = self.answer = self.signature = None
        self.hero = hero or self.hero

    def consider(self, signature, image, context, force=False):
        """Asks if the signature is the same in two consecutive passes (animation finished) and is new."""
        stable, self.previous = signature == self.previous, signature
        now = self.clock()
        self.calls = [t for t in self.calls if now - t < 3600]
        if self.busy or (not force and (not stable or signature == self.signature)):
            return False
        if self.calls and now - self.calls[-1] < self.gap:
            return False
        if len(self.calls) >= self.limit:
            self.error = "AI check: hourly limit reached"
            return False
        self.calls.append(now)
        self.busy = True
        if isinstance(context, dict):
            context = {**context, "current_focus": self.focus}
        threading.Thread(target=self._run, args=(signature, image, context), daemon=True).start()
        return True

    def _run(self, signature, image, context):
        try:
            self.answer, self.error = self.ask(image, context), ""
            # the target stays until it is bought: the model jumped to a different item in every shop (F5 resets)
            owned = context.get("owned_items", []) if isinstance(context, dict) else []
            if not self.focus or self.focus in owned:
                self.focus = self.answer.get("focus")
        except Exception as error:  # a network/quota error must not stop the local suggestion
            self.answer, self.error = None, f"AI check: no answer ({error})"
        # after an error the same shop is asked again after MIN_GAP
        self.signature = None if self.error else signature
        self.busy = False
        self._record(image, context)

    def _record(self, image, context):
        if image is None:
            return
        folder = ROOT / "run"
        folder.mkdir(exist_ok=True)
        stem = folder / (self.tag + time.strftime("-%H%M%S"))
        image.save(stem.with_suffix(".png"))
        stem.with_suffix(".json").write_text(json.dumps(
            {"context": context, "answer": self.answer, "error": self.error},
            ensure_ascii=False, indent=1), encoding="utf-8")

    def current(self, signature):
        return self.answer if signature == self.signature else None
