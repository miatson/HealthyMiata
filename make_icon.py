"""
make_icon.py - draws the HealthyMiata icon and saves it as assets/icon.ico.

Run once with:  py make_icon.py
(Only needed again if you want to change how the icon looks.)
"""

import os

from PIL import Image, ImageDraw

SIZE = 1024                    # draw big, then shrink - gives smooth edges
BACKGROUND = (31, 41, 55)      # dark slate, same as the app's buttons
LINE = (46, 158, 98)           # the app's "OK" green

image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)

# Rounded square background
draw.rounded_rectangle([40, 40, SIZE - 40, SIZE - 40], radius=230, fill=BACKGROUND)

# Heartbeat line: flat, small bump, big spike up and down, flat
points = [(170, 540), (360, 540), (420, 470), (480, 540), (540, 540),
          (610, 250), (690, 790), (750, 540), (854, 540)]
draw.line(points, fill=LINE, width=64, joint="curve")
for x, y in (points[0], points[-1]):                  # round the line ends
    draw.ellipse([x - 32, y - 32, x + 32, y + 32], fill=LINE)

os.makedirs("assets", exist_ok=True)
image.save(os.path.join("assets", "icon.ico"),
           sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
image.resize((256, 256), Image.LANCZOS).save(os.path.join("assets", "icon_preview.png"))
print("Saved assets/icon.ico")
