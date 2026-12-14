"""Draws the app icon (a caption bubble) so no binary assets live in the repo.

    python packaging/make_icon.py packaging/icon.ico     (Windows)
    python packaging/make_icon.py packaging/icon.icns    (Mac)
"""
import sys

from PIL import Image, ImageDraw, ImageFont

out = sys.argv[1] if len(sys.argv) > 1 else "icon.ico"
mac = out.lower().endswith(".icns")
size = 1024 if mac else 256
k = size / 256


def s(*v):
    return tuple(int(round(x * k)) for x in v)


img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle(s(16, 36, 240, 190), radius=int(36 * k), fill=(28, 99, 214, 255))
d.polygon([s(70, 186), s(70, 236), s(120, 186)], fill=(28, 99, 214, 255))
d.rounded_rectangle(s(44, 120, 212, 140), radius=int(10 * k), fill=(255, 255, 255, 255))
d.rounded_rectangle(s(64, 152, 192, 168), radius=int(8 * k), fill=(190, 215, 255, 255))
font = None
for name in ("arialbd.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
             "/Library/Fonts/Arial Bold.ttf", "DejaVuSans-Bold.ttf"):
    try:
        font = ImageFont.truetype(name, int(64 * k))
        break
    except OSError:
        continue
if font is None:
    font = ImageFont.load_default()
d.text(s(128, 78), "A→あ", fill="white", font=font, anchor="mm")
if mac:
    img.save(out)  # Pillow writes the icon sizes macOS needs, 16 to 1024 pixels
else:
    img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
