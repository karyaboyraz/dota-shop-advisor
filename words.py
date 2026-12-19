"""Words drawn on the screen. The code speaks English; a player whose Dota is in Turkish reads Turkish."""
import re
from pathlib import Path

MEMORY = Path(__file__).parent / "run" / "language"
TURKISH = {
    "LIFE FIRST": "ÖNCE CAN", "LIFE": "CAN", "FINISH": "BİTİR", "COMBINE": "BİRLEŞTİR", "BUY": "AL", "SELL": "SAT", "SELL → LIFE": "SAT → CAN",
    "SWAP": "YER DEĞİŞTİR", "MOVE UP": "YUKARI TAŞI",
    "UNPIN": "KİLİDİ AÇ", "PIN": "KİLİTLE", "SAVE GOLD": "BİRİKTİR", "DONE": "TAMAM", "PICK": "SEÇ", "PUT HERE": "TAK", "LEARN": "ÖĞREN",
    "Target": "Hedef", "Error": "Hata", "NO": "✕ ÖNERME", "left click = this match, right click = always": "sol tık = bu maç, sağ tık = hep",
    "No hero data yet (is -gamestateintegration set?). Press F7 to choose the hero":
        "Hero bilgisi yok (-gamestateintegration yazılı mı?). Hero seçmek için F7'ye bas"}
spoken = None


def listen(lines):
    """Finds the game's language from the shop screen and remembers it for the next start."""
    global spoken
    text = " ".join(line[0] for line in lines).upper()
    turkish = len(re.findall(r"RADAK|SAHN|KUL[Iİ]S|G[ÖO]REVLER|DO[ĞGC]A[ÜU]ST", text))
    english = len(re.findall(r"UP NEXT|STAGE|QUESTS|UNCOMMON", text))
    if turkish == english:
        return
    heard = "turkish" if turkish > english else "english"
    if heard != spoken:
        spoken = heard
        MEMORY.parent.mkdir(exist_ok=True)
        MEMORY.write_text(heard, encoding="utf-8")


def language():
    global spoken
    if spoken is None:
        spoken = MEMORY.read_text(encoding="utf-8").strip() if MEMORY.exists() else "english"
    return "Turkish" if spoken == "turkish" else "English"


def say(text):
    """"FINISH → Daedalus ✓" -> "BİTİR → Daedalus ✓" when the game is in Turkish."""
    if language() == "English":
        return text
    if text in TURKISH:
        return TURKISH[text]
    head = re.match(r"(.+?)(?= → | [?✓]$|: |$)", text, re.S)
    return TURKISH.get(head[1], head[1]) + text[head.end():] if head else text
