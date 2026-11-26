"""
transitions.py - full-window animations for HealthyMiata.

Tkinter can't make a single widget see-through, but Windows *can* make a whole
window see-through. So every effect here uses an Overlay: a borderless window
placed exactly on top of the app (or part of it), which we draw on and fade.

  Splash      shown while the app starts: logo, name, an animated heartbeat line
              and live scan progress. Fades away once everything is ready.
  crossfade() screenshot the current page, switch underneath, fade the screenshot out.
  PaintDrip   screenshot the app, switch theme underneath, then paint in the new
              colour pours down with drips, and finally fades into the new theme.
"""

import math
import random
import time
import tkinter

from PIL import ImageGrab, ImageTk

from ui_effects import animate, blend, ease_out_cubic, linear


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def screen_area(widget):
    """(x, y, width, height) of a widget on screen, in real pixels."""
    return widget.winfo_rootx(), widget.winfo_rooty(), widget.winfo_width(), widget.winfo_height()


def screenshot(widget):
    """Take a picture of exactly what a widget currently shows on screen."""
    x, y, w, h = screen_area(widget)
    # Only capture all monitors when the window isn't fully on the main one (it's slower).
    off_main = x < 0 or y < 0 or x + w > widget.winfo_screenwidth() or y + h > widget.winfo_screenheight()
    # include_layered_windows: capture see-through windows too (the app window counts as one
    # after its start-up fade), otherwise we'd get a picture of the desktop behind it.
    return ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=off_main, include_layered_windows=True)


def ease_in_out_sine(t):
    return -(math.cos(math.pi * t) - 1) / 2


def ease_in_quad(t):
    return t * t


# --------------------------------------------------------------------------
# Overlay: a borderless window covering (part of) the app
# --------------------------------------------------------------------------

class Overlay(tkinter.Toplevel):
    def __init__(self, app, cover, bg, image=None):
        super().__init__(app)
        self.withdraw()                       # stay hidden until it's fully drawn - no white flash
        self.overrideredirect(True)           # no title bar or border
        self.configure(bg=bg)
        self.app, self.cover = app, cover
        x, y, self.w, self.h = screen_area(cover)
        self.geometry(f"{self.w}x{self.h}+{x}+{y}")
        self.canvas = tkinter.Canvas(self, width=self.w, height=self.h, bg=bg, highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0)
        self._photo = None
        if image is not None:
            self._photo = ImageTk.PhotoImage(image)
            self.canvas.create_image(0, 0, image=self._photo, anchor="nw")
        self.closed = False

    def show(self):
        self.transient(self.app)              # always stays above the app window
        if self.app.attributes("-topmost"):   # if the app is "always on top", the overlay must be too
            self.attributes("-topmost", True)
        self.deiconify()
        self.lift()
        self.update_idletasks()

    def follow(self):
        """Move along if the app window was moved."""
        x, y, w, h = screen_area(self.cover)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def fade_out(self, duration_ms=300, on_done=None):
        def step(t):
            self.attributes("-alpha", 1 - t)

        def done():
            self.close()
            if on_done:
                on_done()

        animate(self, duration_ms, step, done, easing=ease_in_out_sine)

    def close(self):
        if not self.closed:
            self.closed = True
            self.destroy()


# --------------------------------------------------------------------------
# Launch splash screen
# --------------------------------------------------------------------------

# The heartbeat line from the app icon, as fractions of its box (x, y).
HEARTBEAT = [(0.0, 0.5), (0.28, 0.5), (0.36, 0.38), (0.44, 0.5), (0.52, 0.5),
             (0.62, 0.0), (0.74, 1.0), (0.83, 0.5), (1.0, 0.5)]


class Splash(Overlay):
    """Covers the whole app while it starts, then fades into it."""

    CYCLE = 1.7          # seconds for one heartbeat to draw and fade

    def __init__(self, app, title, colors, family, scaling):
        super().__init__(app, app, bg=colors["bg"])
        self.colors, s = colors, scaling
        c = self.canvas
        cx, cy = self.w / 2, self.h / 2 - 30 * s

        # Heartbeat line, centred above the title.
        box_w, box_h = 260 * s, 110 * s
        left, top = cx - box_w / 2, cy - 70 * s - box_h / 2
        self.points = [(left + px * box_w, top + py * box_h) for px, py in HEARTBEAT]
        self.segment_lengths = [math.dist(a, b) for a, b in zip(self.points, self.points[1:])]
        self.total_length = sum(self.segment_lengths)
        self.line_width = 6 * s
        self.line = c.create_line(0, 0, 0, 0, fill=colors["accent"], width=self.line_width,
                                  capstyle="round", joinstyle="round")
        r = 7 * s
        self.dot_radius = r
        self.dot = c.create_oval(0, 0, 0, 0, fill=colors["accent"], outline="")

        self.title = c.create_text(cx, cy + 30 * s, text=title, fill=colors["text"],
                                   font=(family, -round(34 * s), "bold"))
        self.status = c.create_text(cx, cy + 74 * s, text="Starting…", fill=colors["muted"],
                                    font=(family, -round(16 * s)))
        # A thin progress track under the status text.
        bar_w = 220 * s
        self.bar_left, self.bar_w = cx - bar_w / 2, bar_w
        bar_y = cy + 106 * s
        c.create_line(self.bar_left, bar_y, self.bar_left + bar_w, bar_y, fill=colors["track"],
                      width=3 * s, capstyle="round")
        self.bar = c.create_line(self.bar_left, bar_y, self.bar_left + 1, bar_y, fill=colors["text"],
                                 width=3 * s, capstyle="round")
        self.bar_y = bar_y
        self.progress_shown, self.progress_target = 0.0, 0.0

        self.started = time.perf_counter()
        self.finishing = False

    def set_status(self, text, fraction=None):
        if not self.closed:
            self.canvas.itemconfigure(self.status, text=text)
            if fraction is not None:
                self.progress_target = max(self.progress_target, fraction)

    def run(self):
        self.show()
        self._tick()

    def _point_at(self, distance):
        """The point that's `distance` pixels along the heartbeat line, plus all corners before it."""
        drawn = [self.points[0]]
        for (a, b), length in zip(zip(self.points, self.points[1:]), self.segment_lengths):
            if distance >= length:
                drawn.append(b)
                distance -= length
            else:
                f = distance / length if length else 0
                drawn.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
                break
        return drawn

    def _tick(self):
        if self.closed:
            return
        self.follow()
        phase = ((time.perf_counter() - self.started) / self.CYCLE) % 1.0
        # 0 → 0.65: the line draws itself.  0.65 → 1: it fades into the background.
        draw = ease_out_cubic(min(1.0, phase / 0.65))
        drawn = self._point_at(draw * self.total_length)
        self.canvas.coords(self.line, *[v for p in drawn for v in p] if len(drawn) > 1 else (0, 0, 0, 0))
        fade = max(0.0, (phase - 0.65) / 0.35)
        color = blend(self.colors["accent"], self.colors["bg"], ease_out_cubic(fade))
        self.canvas.itemconfigure(self.line, fill=color)
        hx, hy = drawn[-1]
        r = self.dot_radius * (1 + 0.25 * math.sin(phase * math.pi * 2))
        self.canvas.coords(self.dot, hx - r, hy - r, hx + r, hy + r)
        self.canvas.itemconfigure(self.dot, fill=color)

        self.progress_shown += (self.progress_target - self.progress_shown) * 0.12
        self.canvas.coords(self.bar, self.bar_left, self.bar_y,
                           self.bar_left + max(1, self.bar_w * self.progress_shown), self.bar_y)
        self.after(16, self._tick)

    def finish(self, minimum_seconds=1.4, on_done=None):
        """Fade into the app - but show the splash for at least `minimum_seconds`."""
        if self.finishing or self.closed:
            return
        self.finishing = True
        self.progress_target = 1.0
        wait = max(0.0, minimum_seconds - (time.perf_counter() - self.started))
        self.after(int(wait * 1000) + 250, lambda: self.fade_out(500, on_done))


# --------------------------------------------------------------------------
# Cross-fade (used when switching tabs)
# --------------------------------------------------------------------------

def crossfade(app, area, bg, change, duration_ms=280):
    """Show a picture of `area`, run change() underneath, then fade the picture away."""
    try:
        overlay = Overlay(app, area, bg=bg, image=screenshot(area))
    except Exception:
        change()                    # screenshots not possible - just switch without the effect
        return None
    overlay.show()
    change()
    # Let Windows fully paint the new page (still hidden under the picture) before fading,
    # otherwise half-drawn cards would show through as dark boxes.
    app.update()
    overlay.after(30, overlay.fade_out, duration_ms)
    return overlay


# --------------------------------------------------------------------------
# Paint drip (used when changing themes)
# --------------------------------------------------------------------------

class PaintDrip(Overlay):
    """Paint in the new theme's colour pours over a picture of the old theme and drips down."""

    DURATION = 1.45      # seconds for the paint to cover everything

    def __init__(self, app, image, old_bg):
        super().__init__(app, app, bg=old_bg, image=image)
        rng = random.Random()
        w, h = self.w, self.h
        self.drips = []
        x = rng.uniform(-20, 30)
        while x < w + 40:                                   # drips spread across the whole width
            width = rng.uniform(14, 42) * (w / 1000)
            self.drips.append({
                "x": x,
                "half": width,
                "length": rng.uniform(0.18, 0.55) * h,      # how far ahead of the main paint it runs
                "speed": rng.uniform(0.9, 1.7),             # some drips race ahead, some lag behind
                "delay": rng.uniform(0.0, 0.25),
                "drop": rng.random() < 0.35,                # a few shed a falling droplet
            })
            x += width * 2 + rng.uniform(10, 70) * (w / 1000)
        self.wobble = rng.uniform(0, 6.28)
        self.samples = [i * w / 140 for i in range(141)]    # x positions along the paint's edge

    def run(self, new_bg, sheen, on_covered):
        """Animate the pour. on_covered() is called once the paint covers everything."""
        c = self.canvas
        self.paint = c.create_polygon(0, 0, 0, 0, 0, 0, fill=new_bg, outline="", smooth=True, splinesteps=4)
        self.edge = c.create_line(0, 0, 0, 0, fill=sheen, width=max(2, round(self.w / 500)), smooth=True,
                                  splinesteps=4, capstyle="round")
        self.droplets = [c.create_oval(0, 0, 0, 0, fill=new_bg, outline="") for d in self.drips if d["drop"]]
        self.show()
        self.started = time.perf_counter()
        self.on_covered = on_covered
        self._tick()

    def _edge_y(self, x, t):
        """How far down the paint has reached at horizontal position x, at time t (0..1)."""
        w, h = self.w, self.h
        # The main body of paint: slow at first, then it floods down.
        base = ease_in_quad(t) * (h + 0.6 * h) - 0.08 * h
        base += math.sin(x / (w / 9) + self.wobble + t * 4) * h * 0.012     # a gently uneven edge
        reach = 0.0
        for d in self.drips:
            local = min(1.0, max(0.0, (t - d["delay"]) * d["speed"]))
            if local <= 0:
                continue
            dx = (x - d["x"]) / d["half"]
            if abs(dx) < 1:
                # A rounded "finger" of paint: tall in the middle, curving to nothing at the sides.
                reach = max(reach, d["length"] * ease_out_cubic(local) * math.sqrt(1 - dx * dx))
        return base + reach

    def _tick(self):
        if self.closed:
            return
        t = min(1.0, (time.perf_counter() - self.started) / self.DURATION)
        edge = [(x, self._edge_y(x, t)) for x in self.samples]
        # The shape: along the top (well outside the window), down the sides, and along the wavy
        # edge. Corner points are repeated 3 times - that keeps them sharp when the shape is
        # smoothed, so the paint really reaches the corners.
        left, right, top = -60, self.w + 60, -60
        corners_start = [left, top] * 3 + [left, edge[0][1]] * 3
        corners_end = [right, edge[-1][1]] * 3 + [right, top] * 3
        flat = corners_start + [v for p in edge for v in p] + corners_end
        self.canvas.coords(self.paint, *flat)
        self.canvas.coords(self.edge, *[v for p in edge for v in p])

        # Droplets break off the drips that have one, and fall a little ahead.
        drops = [d for d in self.drips if d["drop"]]
        for oval, d in zip(self.droplets, drops):
            local = min(1.0, max(0.0, (t - d["delay"]) * d["speed"]))
            tip = self._edge_y(d["x"], t)
            if local < 0.35:
                self.canvas.coords(oval, 0, 0, 0, 0)
                continue
            gap = (local - 0.35) * d["length"] * 0.9
            r = d["half"] * 0.55
            cy = tip + gap + r
            self.canvas.coords(oval, d["x"] - r, cy - r * 1.15, d["x"] + r, cy + r)

        if t < 1.0:
            self.after(16, self._tick)
        else:
            self.on_covered()
