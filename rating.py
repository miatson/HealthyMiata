"""
rating.py - the "HealthyMiata rating": one score from 0 to 100% for the whole PC.

How the score works: start at 100, and every issue or warning takes points away.
How many depends on how much that problem matters - a failing disk or a missing
antivirus costs far more than too many startup programs. Problems that already
stopped (for example graphics hangs that haven't come back) cost only a little.

  health_score(results)  -> 0..100
  rating_word(score)     -> "Excellent" / "Good" / "Fair" / "Needs attention"
  RatingGauge            -> the animated ring shown on the Health tab
"""

import math
import tkinter

from PIL import Image, ImageDraw, ImageTk

import theme as T
from checks import BAD, WARN
from i18n import t
from ui_effects import _Themed, animate, blend, resolve

# Points taken away for each check: (when it's an issue, when it's a warning)
WEIGHTS = {
    "t_disk_health":     (25, 12),
    "t_security":        (20, 7),
    "t_hardware":        (16, 8),
    "t_restarts":        (16, 8),
    "t_disk_errors":     (14, 7),
    "t_bsod":            (14, 7),
    "t_device_errors":   (12, 6),
    "t_problem_devices": (10, 5),
    "t_gpu":             (10, 5),
    "t_update":          (8, 4),
    "t_bios":            (6, 4),
    "t_storage":         (7, 3),
    "t_memory":          (6, 3),
    "t_crashes":         (5, 3),
    "t_startup":         (4, 2),
    "t_uptime":          (3, 2),
}
QUIET_PENALTY = 2        # a problem that has already stopped


def health_score(results):
    score = 100
    for r in results:
        bad, warn = WEIGHTS.get(r.key, (6, 3))
        if r.status == BAD:
            score -= bad
        elif r.status == WARN:
            score -= QUIET_PENALTY if r.extra.get("quiet") else warn
    return max(0, min(100, round(score)))


def rating_band(score):
    """(word key, colour) for a score."""
    if score >= 90:
        return "rating_excellent", T.STATUS_STYLE["ok"]["color"]
    if score >= 75:
        return "rating_good", T.STATUS_STYLE["ok"]["color"]
    if score >= 55:
        return "rating_fair", T.STATUS_STYLE["warn"]["color"]
    return "rating_poor", T.STATUS_STYLE["bad"]["color"]


def rating_word(score):
    return t(rating_band(score)[0])


class RatingGauge(_Themed, tkinter.Canvas):
    """A ring that fills up to the score, with the number in the middle and the
    label + rating word to its left. The ring is drawn with Pillow (4x size, then
    shrunk), so its edges are smooth."""

    def __init__(self, master, family):
        s = _Themed.scaling
        self.family = family
        self.ring = round(80 * s)
        self.thickness = round(7 * s)
        super().__init__(master, width=round(250 * s), height=round(88 * s), bg=resolve(T.CARD),
                         highlightthickness=0, bd=0)
        _Themed.all_labels.append(self)           # so it's recoloured when the theme changes
        self.shown = None                         # the number currently displayed (None = no score yet)
        self.target = None
        self._photo = None
        self._animation = 0
        self.draw()

    def apply_theme(self):
        self.configure(bg=resolve(T.CARD))
        self.draw()

    def set_score(self, score):
        """Count up (or down) smoothly from the current number to the new score."""
        start = self.shown if self.shown is not None else 0
        self.target = score
        self._animation += 1
        my_animation = self._animation

        def step(p):
            if my_animation == self._animation:
                self.shown = start + (score - start) * p
                self.draw()

        animate(self, 1100, step)

    def clear(self):
        """No score (while scanning)."""
        self._animation += 1
        self.shown = self.target = None
        self.draw()

    def _ring_image(self, fraction, color):
        ss, size, width = 4, self.ring, self.thickness
        img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        box = [width * ss / 2, width * ss / 2, size * ss - width * ss / 2, size * ss - width * ss / 2]
        draw.ellipse(box, outline=resolve(T.BORDER), width=width * ss)
        if fraction > 0:
            draw.arc(box, start=-90, end=-90 + 360 * fraction, fill=color, width=width * ss)
            # Round caps at both ends of the coloured arc. Pillow draws a thick arc *inward* from
            # its box, so the middle of the stroke is half a stroke-width inside the box edge.
            box_radius = (box[2] - box[0]) / 2
            cx, cy, radius = size * ss / 2, size * ss / 2, box_radius - width * ss / 2
            for angle in (-90, -90 + 360 * fraction):
                x = cx + radius * math.cos(math.radians(angle))
                y = cy + radius * math.sin(math.radians(angle))
                draw.ellipse([x - width * ss / 2, y - width * ss / 2, x + width * ss / 2, y + width * ss / 2],
                             fill=color)
        return ImageTk.PhotoImage(img.resize((size, size), Image.LANCZOS))

    def draw(self):
        s = _Themed.scaling
        self.delete("all")
        w, h = int(self.cget("width")), int(self.cget("height"))
        ring_left = w - self.ring
        cy = h / 2
        if self.shown is None:
            word, color, fraction, number = "", resolve(T.MUTED), 0, "–"
        else:
            word_key, band_color = rating_band(self.target if self.target is not None else round(self.shown))
            # the ring's colour eases in from grey as it fills
            color = blend(T.MUTED, band_color, min(1.0, self.shown / max(1, self.target or 1)))
            word, fraction, number = t(word_key), self.shown / 100, f"{round(self.shown)}%"
        self._photo = self._ring_image(fraction, color)
        self.create_image(ring_left, cy, image=self._photo, anchor="w")
        self.create_text(ring_left + self.ring / 2, cy, text=number, fill=resolve(T.TEXT),
                         font=(self.family, -round(19 * s), "bold"))
        self.create_text(ring_left - round(14 * s), cy - round(11 * s), text=t("rating_label"), anchor="e",
                         fill=resolve(T.MUTED), font=(self.family, -round(13 * s)))
        if word:
            self.create_text(ring_left - round(14 * s), cy + round(11 * s), text=word, anchor="e",
                             fill=color, font=(self.family, -round(16 * s), "bold"))
