# Dota Shop Advisor

[Türkçe](README.tr.md)

A Windows overlay for **Midway of Madness**, the co-op mode in Dota 2. It reads the shop screen and marks **one** thing to
do right now for your hero, your gold and the items you hold: buy, finish, pin, reroll, buy a life or save gold.

It only gives advice. It does not click, does not press keys and does not read the game's memory. It uses a screenshot and
Valve's official [Game State Integration](https://developer.valvesoftware.com/wiki/Counter-Strike:_Global_Offensive_Game_State_Integration).
It is not affiliated with Valve. Use it at your own risk.

![The overlay tells the player to finish Assault Cuirass](images/finish.jpg)

More examples. The shops are from my own matches with the Turkish client, so some augment texts are in Turkish. The frames were
drawn afterwards on the saved screens, where this version puts them, with the English labels:

| | |
|---|---|
| ![Buy Aghanim's Shard](images/buy.jpg) A discounted Aghanim's Shard | ![Pin Assault Cuirass](images/pin.jpg) Pin the goal item for the next shop |
| ![Buy a life](images/life.jpg) No lives left in act 3: buy one first | ![Reroll](images/reroll.jpg) Nothing useful here: reroll |
| ![Pick a souvenir](images/pick.jpg) Souvenir choice | ![Put the augment here](images/socket.jpg) Which item gets the new augment |

## What it looks at

- All 31 heroes of the mode, each with its own item pool and item values for act 1, 2 and 3
- Prices, discounts, inflation, red penalties and the augment on every card
- Pins, limited time offers, free and paid rerolls, lives
- NPC offers and souvenir choices after a stage
- Which socket a waiting augment should go into
- Which ability gets your next skill point (from the most common skill order of each hero in this mode)
- On the hero selection screen: the strongest free hero you have not yet beaten the grand finale with

It picks one goal item and tries to stay on it, so you collect fewer loose components. The goal changes when another item
becomes clearly better, or when you pin something else.

## Install

1. [Download the ZIP](https://github.com/karyaboyraz/dota-shop-advisor/releases/latest/download/dota-shop-advisor.zip) and extract it to a folder.
2. Double-click `INSTALL.bat`. If Windows warns you, choose **More info → Run anyway**. It
   - installs Python 3.12 if you do not have it, and three Python packages into this folder,
   - adds the Windows English text recognition (OCR) if it is missing; this needs an administrator prompt,
   - copies one Game State Integration config file into the `cfg` folder of Dota 2.
3. Steam → Dota 2 → Properties → Launch Options: add `-gamestateintegration`
4. In Dota's video settings choose **Borderless Window**, then restart Dota.
5. Double-click `START.bat`. No window opens. The frame appears when a shop opens.

Updates are automatic: `START.bat` checks GitHub for a newer release and installs it before the overlay starts (offline: skipped). If an update ever breaks, extract the ZIP over the folder and run `INSTALL.bat` again.

## Frames and keys

The label on the frame says what to do: `BUY`, `FINISH`, `COMBINE`, `PIN`, `UNPIN`, `REROLL`, `LIFE`, `SELL`,
`SAVE GOLD`, `PICK`, `DONE`.
When there is nothing left to do in the shop, a turquoise `PUT HERE` frame shows which item should get a waiting augment.
Outside the shop, when you have a skill point to spend, a green `LEARN` frame marks the ability to level.
If your Dota is in Turkish, the labels are in Turkish too.

| Key | What it does |
|---|---|
| F5 | Forget the current goal item |
| F7 | Step through the heroes, if the game sends no data; the name is shown |
| F8 | Show or hide the name of the goal item |
| F9 | Save the screen and the text that was read to the `run` folder, for bug reports |
| F10 | Quit |

F5 to F9 work only while Dota is in front. F10 works in every window.

## Do not suggest an item

A teammate already carries that aura, or you simply do not want an item? Under the advice there is a red `NO: <item>` button.
Left click: it is not suggested again in this match. Right click: never again. You can also hold the mouse over an item in
the shop and press Delete (Shift+Delete: never again). Skipped items are listed under the button with `↺`; click one to allow
it again. The list is kept in `run\skip.json`.

## How it decides

There is no AI model in the normal loop. Windows OCR reads the screen, and a rule-based planner goes through a fixed order: a
life when it matters, finish an item, buy a part, pin, reroll, save. Every item has a 0-100 score for each hero and act.
Augments, penalties and rerolls are compared in gold.

The rules come from the game files and from public replays: 2,463 matches, of which 2,049 (about 8,200 player runs) were at
difficulty 4-7. They showed, for example, what a life, a reroll or an NPC offer is worth and how much gold each stage pays.

How good is it? Six AI agents solved 48 shops from YouTube match videos (six heroes) without seeing the overlay's move, two
opinions per shop. They did see its item scores, so this tests the decisions, not the scores. On the first run each set of
opinions accepted 41 of 48 moves, and in three shops both called the move a mistake. After fixing those faults, the same shops
gave 44 and 42 of 48, and no shop where both called it a mistake. Expect worse in your own games: the fixes were made on these
very shops.

## When Dota is patched

At start, and when Dota restarts, the overlay checks the game version. After a patch it downloads the new price, recipe and
pool files from the public [GameTracking-Dota2](https://github.com/SteamDatabase/GameTracking-Dota2) repository, tests them
and keeps the old ones if something is broken. It only downloads files. Log: `run\update.log`.

## Limits

- The English and Turkish clients are supported. It was played in the Turkish client at 2560x1440. The English client was
  tested on frames from seven match videos, not in a live match yet.
- Use a 16:9 screen. 1920x1080 was tested by scaling down 1,396 saved screens from my own matches: 97.6% gave the same
  advice, not on a real 1080p monitor yet.
  Other aspect ratios and shops with 5-6 columns are untested.
- It was played live on difficulty 5 with seven heroes: Dawnbreaker, Muerta, Legion Commander, Axe, Dark Seer, Hoodwink and
  Windranger. Four more were checked on video frames: Keeper of the Light, Lina,
  Snapfire and Troll Warlord. The other 20 were only checked on shops taken from replays.
- The last check used 124 replay shops that were not used during development, 4 for each of the 31 heroes. Two AI judges solved them
  without seeing the overlay's answer. Both accepted the overlay's move in 110, neither did in 8. It shows how often the advice
  is reasonable, not how often you win.
- The advice is not always right and does not guarantee a win.
- No frame at all? Check the launch option, the borderless window setting and `run\crash.log`. If a box says "No hero data
  yet", the launch option is missing or Dota was not restarted.

Bug reports are welcome. Press F9 in the shop and attach the two files from `run`. Your Steam ID and match ID are not in them,
but the picture and the text can contain player names that were on the screen, so check both before you post.

## User count

`INSTALL.bat` asks if your PC may be counted as a user. Only if you answer yes, the overlay sends three things once a day: a
random ID made on your PC (the same one every day, so a PC is counted once), the overlay version and the label language. No
name, Steam ID, match or hardware data is sent. The server uses your IP address only to limit the request rate and does not
store it. Everything works the same if you say no. The code is in [usage.py](usage.py) and [stats/](stats). To change your
answer, run `.venv\Scripts\python.exe usage.py no` (or `yes`) in the folder.

Apart from that, the overlay goes online only to download new game files after a Dota patch, and `START.bat` asks GitHub once per start whether a newer release exists (no data about you is sent).

## Optional AI check

Off by default and not needed. If you run an OpenAI-compatible server, put the full address, for example
`http://localhost:4000/v1/chat/completions`, in `ai.url` and the key in `litellm.key`. The overlay then asks a model (named
`claude-sonnet`) about choice screens it does not know. Started with `--ai-check` it asks about every move too; in my
matches that did not make the advice better. Your shop screenshots are sent to that server, and a copy of each stays in the
`run` folder.

## Sources

- Item, augment and mode rules: Dota 2 game files (© Valve), updates from SteamDatabase/GameTracking-Dota2
- Match data: [OpenDota](https://www.opendota.com) and public replays
- Item scores: a table based on winning builds and my own judgement, with statistics from
  [midwaymadness.org](https://midwaymadness.org) and [dotacounterpick.com](https://dotacounterpick.com); 1,542 player runs from
  OpenDota (23 to 96 per hero); [thewondercow's hero cheat sheets](https://www.youtube.com/watch?v=CyHEiwndAuc) for 20 of the
  31 heroes
- Souvenir and NPC scores: the same sources, adjusted with the replays
- Skill-point orders: the most common order per hero from [sweetdotahub.ru, Balagan statistics](https://sweetdotahub.ru/balagan/)
  (18 Dec 2026 snapshot), used as their [FAQ](https://sweetdotahub.ru/faq/#stats) allows with a link back. `skills.json` is
  derived from their numbers and is not covered by any licence of this repository

The data belongs to its owners. The overlay was built with a lot of help from Claude.
