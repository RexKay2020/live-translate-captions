"""Draws the app icon (a caption bubble) so no binary assets live in the repo."""
import sys

from PIL import Image, ImageDraw, ImageFont

size = 256
img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((16, 36, 240, 190), radius=36, fill=(28, 99, 214, 255))
d.polygon([(70, 186), (70, 236), (120, 186)], fill=(28, 99, 214, 255))
d.rounded_rectangle((44, 120, 212, 140), radius=10, fill=(255, 255, 255, 255))
d.rounded_rectangle((64, 152, 192, 168), radius=8, fill=(190, 215, 255, 255))
try:
    font = ImageFont.truetype("arialbd.ttf", 64)
except OSError:
    font = ImageFont.load_default()
d.text((128, 78), "A→あ", fill="white", font=font, anchor="mm")
img.save(sys.argv[1] if len(sys.argv) > 1 else "icon.ico",
         sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
