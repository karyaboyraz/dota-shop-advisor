"""Test of Windows OCR + matching with a synthetic shop image."""
from PIL import Image, ImageDraw, ImageFont

import matcher
from gamedata import Catalog
from overlay import ocr_lines

image = Image.new("RGB", (900, 300), (25, 20, 18))
draw = ImageDraw.Draw(image)
font = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 20)
for i, text in enumerate(["Kaya and Sange", "Broadsword", "Aeon Disk"]):
    draw.text((40 + i * 280, 60), text, font=font, fill=(235, 225, 200))
found = [key for key, _ in matcher.find_items(Catalog(), ocr_lines(image))]
print(found)
assert found == ["item_kaya_and_sange", "item_broadsword", "item_aeon_disk"]
