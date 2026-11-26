"""
transitions.py - full-window animations for HealthyMiata.

Tkinter can't make a single widget see-through, but Windows *can* make a whole
window see-through. So these effects use an Overlay: a borderless window placed
exactly on top of the app (or part of it), which we draw on and then fade away.

  Splash      shown while the app starts: name, an animated heartbeat line and live
              progress. Stays until everything is built, then fades into the app.
  crossfade() takes a picture of an area, makes a change underneath, then fades the
              picture away - a smooth blend from old to new (tabs and theme changes).
"""

import math
import time
import tkinter

from PIL import Image, ImageDraw, ImageGrab, ImageTk

from ui_effects import animate, blend, ease_out_cubic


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
    # include_layered_windows: also capture see-through windows (otherwise a fading window
    # would be missing from the picture).
    return ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=off_main, include_layered_windows=True)


def ease_in_out_sine(t):
    return -(math.cos(math.pi * t) - 1) / 2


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
        """Move along if the app window was moved (only touches the window when it actually moved)."""
        area = screen_area(self.cover)
        if area != getattr(self, "_last_area", None):
            self._last_area = area
            x, y, w, h = area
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
    """Covers the whole app while it starts. The heartbeat line loops until finish() is called."""

    CYCLE = 1.7          # seconds for one heartbeat to draw and fade

    def __init__(self, app, title, colors, family, scaling, status=""):
        super().__init__(app, app, bg=colors["bg"])
        self.colors, s = colors, scaling
        self.family, self.scaling = family, scaling
        c = self.canvas
        cx, cy = self.w / 2, self.h / 2 - 30 * s
        self.cx = cx

        # Heartbeat line, centred above the title.
        box_w, box_h = 260 * s, 110 * s
        left, top = cx - box_w / 2, cy - 70 * s - box_h / 2
        self.points = [(left + px * box_w, top + py * box_h) for px, py in HEARTBEAT]
        self.segment_lengths = [math.dist(a, b) for a, b in zip(self.points, self.points[1:])]
        self.total_length = sum(self.segment_lengths)
        self.line = c.create_line(0, 0, 0, 0, fill=colors["accent"], width=6 * s,
                                  capstyle="round", joinstyle="round")
        self.dot_radius = 7 * s
        self.dot = c.create_oval(0, 0, 0, 0, fill=colors["accent"], outline="")

        c.create_text(cx, cy + 30 * s, text=title, fill=colors["text"], font=(family, -round(34 * s), "bold"))
        self.status = c.create_text(cx, cy + 74 * s, text=status, fill=colors["muted"],
                                    font=(family, -round(16 * s)))
        # A thin progress bar under the status text.
        bar_w = 220 * s
        self.bar_left, self.bar_w, self.bar_y = cx - bar_w / 2, bar_w, cy + 106 * s
        c.create_line(self.bar_left, self.bar_y, self.bar_left + bar_w, self.bar_y, fill=colors["track"],
                      width=3 * s, capstyle="round", tags=("progress",))
        self.bar = c.create_line(self.bar_left, self.bar_y, self.bar_left + 1, self.bar_y, fill=colors["text"],
                                 width=3 * s, capstyle="round", tags=("progress",))
        self._button_images = []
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

    # ------------------------------------------------------------ first-launch language picker

    def _rounded(self, w, h, radius, fill, border):
        """A smooth (anti-aliased) rounded rectangle picture."""
        ss = 4
        img = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
        ImageDraw.Draw(img).rounded_rectangle([0, 0, w * ss - 1, h * ss - 1], radius=radius * ss, fill=fill,
                                              outline=border, width=2 * ss)
        photo = ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS))
        self._button_images.append(photo)       # keep a reference, or Tk would forget the picture
        return photo

    def ask_language(self, languages, prompt, on_choice):
        """Show a button per language (instead of the progress bar) and wait for a click.
        The heartbeat keeps looping meanwhile."""
        c, s = self.canvas, self.scaling
        c.itemconfigure("progress", state="hidden")
        c.itemconfigure(self.status, text=prompt, fill=self.colors["text"])
        w, h, gap = round(180 * s), round(52 * s), round(16 * s)
        x = self.cx - (len(languages) * w + (len(languages) - 1) * gap) / 2
        y = self.bar_y - 4 * s
        for code, name in languages.items():
            tag = "lang_" + code
            normal = self._rounded(w, h, round(12 * s), self.colors["button"], self.colors["track"])
            hover = self._rounded(w, h, round(12 * s), self.colors["button_hover"], self.colors["accent"])
            image = c.create_image(x, y, image=normal, anchor="nw", tags=(tag, "language_button"))
            c.create_text(x + w / 2, y + h / 2, text=name, fill=self.colors["text"],
                          font=(self.family, -round(17 * s), "bold"), tags=(tag, "language_button"))

            def enter(event, i=image, img=hover):
                c.itemconfigure(i, image=img)
                c.configure(cursor="hand2")

            def leave(event, i=image, img=normal):
                c.itemconfigure(i, image=img)
                c.configure(cursor="")

            c.tag_bind(tag, "<Enter>", enter)
            c.tag_bind(tag, "<Leave>", leave)
            c.tag_bind(tag, "<Button-1>", lambda event, code_=code: self._choose(code_, on_choice))
            x += w + gap

    def _choose(self, code, on_choice):
        self.canvas.delete("language_button")
        self.canvas.configure(cursor="")
        self.canvas.itemconfigure("progress", state="normal")
        self.canvas.itemconfigure(self.status, fill=self.colors["muted"])
        on_choice(code)

    def _points_up_to(self, distance):
        """The heartbeat line's points from the start up to `distance` pixels along it."""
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
        drawn = self._points_up_to(ease_out_cubic(min(1.0, phase / 0.65)) * self.total_length)
        self.canvas.coords(self.line, *[v for p in drawn for v in p])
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
        self.app.after(16, self._tick)        # timer on the main window (see ui_effects.animate)

    def finish(self, minimum_seconds=1.4, on_done=None, ready_text=""):
        """Fade into the app - but show the splash for at least `minimum_seconds`."""
        if self.finishing or self.closed:
            return
        self.finishing = True
        self.progress_target = 1.0
        self.set_status(ready_text)
        wait = max(0.0, minimum_seconds - (time.perf_counter() - self.started))
        self.app.after(int(wait * 1000) + 300, lambda: self.fade_out(500, on_done))


# --------------------------------------------------------------------------
# Cross-fade (tab switches and theme changes)
# --------------------------------------------------------------------------

def crossfade(app, area, bg, change, duration_ms=300):
    """Show a picture of `area`, run change() underneath, then fade the picture away."""
    try:
        overlay = Overlay(app, area, bg=bg, image=screenshot(area))
    except Exception:
        change()                    # screenshots not possible - just switch without the effect
        return None
    overlay.show()
    change()
    # Let Windows fully paint the change (still hidden under the picture) before fading,
    # otherwise half-drawn parts could show through.
    app.update()
    app.after(30, lambda: None if overlay.closed else overlay.fade_out(duration_ms))
    return overlay
