"""When Dota is patched, refreshes the price, recipe and pool files. Valve patches this mode several times a week; with an old
file the advice silently goes wrong. The new files come from the public SteamDatabase/GameTracking-Dota2 repository
(read only, no information is sent), are tried in a separate folder, and if broken the old ones stay in use. By hand: python patches.py"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
DATA, NEW, OLD, NOTE = (HERE / name for name in ("gamedata", "gamedata.new", "gamedata.old", "gamedata/version.json"))
DEPOT = "https://raw.githubusercontent.com/SteamDatabase/GameTracking-Dota2/master/game/"
ADDON, PACK = "dota_addons/dark_carnival/", "dota/pak01_dir/"
FILES = {**{f"{n}.txt": f"{ADDON}scripts/npc/{n}.txt" for n in (
            "npc_items_affixes", "npc_items_affixes_event_npcs", "npc_items_custom", "npc_items_levels_override", "npc_items_relics",
            "npc_items_souvenir_affixes")},
         "addon_english.txt": f"{ADDON}resource/addon_english.txt", "items.txt": f"{PACK}scripts/npc/items.txt",
         **{f"{n}.txt": f"{PACK}resource/localization/{n}.txt" for n in ("abilities_english", "dark_carnival_game_mode_english")},
         **{f"dark_carnival_game_mode{n}.vdata": f"{PACK}scripts/dark_carnival_game_mode{n}.vdata" for n in (
            "", "_encounters", "_modifiers", "_item_rarity")},
         "item_pool.vdata": f"{PACK}scripts/dark_carnival_game_mode_item_pool.vdata"}


def number(text):
    found = re.search(r"ClientVersion=(\d+)", text)
    return int(found[1]) if found else None


def installed():
    """Version of the Dota on this computer; None if not found."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
        listed = (steam / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
        for root in [steam, *(Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', listed))]:
            info = root / "steamapps/common/dota 2 beta/game/dota/steam.inf"
            if info.exists():
                return number(info.read_text(encoding="utf-8", errors="replace"))
    except (ImportError, OSError):
        pass
    return None


def fetch(path, wait=20):
    with urllib.request.urlopen(DEPOT + path, timeout=wait) as answer:
        return answer.read()


def known():
    try:
        return json.loads(NOTE.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return None


def waiting():
    """Has a new patch been installed and its files reached the repository?  -> version or None"""
    game = installed()
    if not game or game == known():
        return None
    try:
        there = number(fetch("dota/steam.inf", 4).decode("utf-8", "replace"))
    except OSError:
        return None
    return game if there and there >= game else None


def bare(data):
    return re.sub(rb"[\s,]+|format:generic:version|[{}]", b"", data)


def check():
    """Can all the overlay's tables be built from the files in the DSA_DATA folder? Runs in a separate process."""
    import augments
    import gamedata
    import matcher
    import reader
    import shopgen
    catalog, pools = gamedata.Catalog(), gamedata.load_pools()
    rules, (numbers, antiques, offers) = augments.rules(), shopgen.rules()
    heroes = augments.affixes()[0]
    assert len(catalog.items) > 250 and len(pools) >= 31, (len(catalog.items), len(pools))
    lost = {key for pool in pools.values() for key in pool if "_relic_" not in key and key not in catalog.items}
    assert not lost, f"unknown item in the pool: {lost}"
    assert all(p in catalog.items for v in catalog.items.values() for option in v["options"] for p in option), "unknown part"
    assert len(rules["price"]) >= 4 and len(rules["penalty"]) > 5 and all(rules["tool"].values()), rules
    assert len(numbers) > 20 and len(antiques) > 5 and len(offers) > 10 and len(reader.offers_of(catalog)) > 40
    for hero in pools:
        assert len(heroes[hero]) > 5 and matcher.likely_keys(catalog, hero), hero


def refresh(log=print):
    """Refreshes if needed. True: the files changed."""
    version = waiting()
    if not version:
        return False
    started = time.time()
    shutil.rmtree(NEW, ignore_errors=True)
    shutil.copytree(DATA, NEW)
    changed = []
    for name, path in FILES.items():
        data = fetch(path)
        if bare(data) != bare((DATA / name).read_bytes() if (DATA / name).exists() else b""):
            (NEW / name).write_bytes(data)
            changed.append(name)
    (NEW / NOTE.name).write_text(json.dumps({"version": version}), encoding="utf-8")
    if changed:
        trial = subprocess.run([sys.executable, str(HERE / "patches.py"), "--check"], cwd=HERE, env={**os.environ, "DSA_DATA": str(NEW)},
                               capture_output=True, text=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if trial.returncode:
            log(f"{version}: new files could not be read, keeping the old ones: {trial.stderr[-600:]}")
            return False
    shutil.rmtree(OLD, ignore_errors=True)
    DATA.rename(OLD)
    NEW.rename(DATA)
    log(f"{version}: {len(changed)} files changed {changed} ({time.time() - started:.1f} s)")
    return bool(changed)


def quietly():
    """At overlay start: never block the startup, whatever happens."""
    def whole():
        if OLD.exists() and not DATA.exists():  # an interrupted swap
            OLD.rename(DATA)

    def note(text):
        (HERE / "run").mkdir(exist_ok=True)
        with open(HERE / "run" / "update.log", "a", encoding="utf-8") as out:
            out.write(time.strftime("%Y-%m-%d %H:%M ") + text + "\n")
    try:
        whole()
        return refresh(note)
    except Exception as error:
        note(f"update failed: {error!r}")
        whole()
        return False


if __name__ == "__main__":
    if "--check" in sys.argv:
        check()
    else:
        print("Dota", installed(), "data", known(), "updated" if refresh() else "no change")
