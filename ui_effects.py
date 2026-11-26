"""
ui_effects.py - fast text, animations and small widgets for the HealthyMiata window.

  FastLabel          plain text that's much faster than CTkLabel (follows the theme itself)
  animate()          runs a function ~60 times a second for a short time (for slides/fades)
  blend()            mixes two colours, e.g. halfway between grey and green
  fade_in()          makes all the text inside a widget fade in
  SmoothScrollFrame  a scrollable list that glides instead of jumping
  TabSwitcher        text tabs with an underline that slides to the tab you click
  Toast              a little message that pops up at the bottom ("Copied!")

Why FastLabel? Every CTkLabel is a small drawing canvas plus a label. With a few
hundred of them, scrolling, fading and switching themes get slow. A plain
tkinter Label is far cheaper, so we use it for all text and recolour it ourselves.
"""

import time
import tkinter

import customtkinter as ctk


# --------------------------------------------------------------------------
# Colours
# --------------------------------------------------------------------------

def resolve(color):
    """Colours are often (light mode, dark mode) pairs - pick the one in use right now."""
    if isinstance(color, (tuple, list)):
        return color[1] if ctk.get_appearance_mode() == "Dark" else color[0]
    return color


def blend(color_a, color_b, amount):
    """Mix two '#rrggbb' colours. amount=0 gives color_a, amount=1 gives color_b."""
    a, b = resolve(color_a), resolve(color_b)
    rgb_a = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    rgb_b = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(rgb_a, rgb_b))


# --------------------------------------------------------------------------
# Fast text
# --------------------------------------------------------------------------

class _Themed:
    """Shared by FastLabel and FastFrame: theme tracking + DPI-scaled spacing."""

    all_labels = []        # every fast widget, so we can recolour them when the theme changes
    scaling = 1.0          # Windows display scaling (e.g. 1.25 at 125%)

    # Spacing given to pack()/grid() is scaled like CustomTkinter does, so
    # everything lines up at 125% / 150% Windows scaling too.
    @staticmethod
    def _scaled(options):
        for key in ("padx", "pady"):
            if key in options:
                value = options[key]
                options[key] = (tuple(round(v * _Themed.scaling) for v in value)
                                if isinstance(value, (tuple, list)) else round(value * _Themed.scaling))
        return options

    def pack(self, **options):
        return super().pack(**self._scaled(options))

    def grid(self, **options):
        return super().grid(**self._scaled(options))

    @classmethod
    def refresh_theme(cls):
        """Recolour every fast widget for the current light/dark mode."""
        alive = []
        for widget in _Themed.all_labels:
            try:
                widget.apply_theme()
                alive.append(widget)
            except tkinter.TclError:      # the widget was destroyed
                pass
        _Themed.all_labels = alive

    @classmethod
    def forget_destroyed(cls):
        _Themed.all_labels = [w for w in _Themed.all_labels if w.winfo_exists()]

    @classmethod
    def set_scaling(cls, value):
        _Themed.scaling = value     # stored on the shared base, so every fast widget sees it


class FastFrame(_Themed, tkinter.Frame):
    """A plain, invisible container (much cheaper than a transparent CTkFrame)."""

    def __init__(self, master, bg, **kwargs):
        self.bg_color = bg
        if "height" in kwargs:
            kwargs["height"] = round(kwargs["height"] * _Themed.scaling)
        super().__init__(master, bg=resolve(bg), bd=0, highlightthickness=0, **kwargs)
        _Themed.all_labels.append(self)

    def apply_theme(self):
        self.configure(bg=resolve(self.bg_color))


class FastLabel(_Themed, tkinter.Label):
    """A plain, fast text label that follows HealthyMiata's light/dark theme.

    color and bg are (light, dark) pairs (or one fixed colour).
    wrap is the line width in the same units CustomTkinter uses (0 = no wrapping).
    """

    family = "Segoe UI"

    def __init__(self, master, text, size=16, weight="normal", color="#000000", bg="#ffffff", wrap=0, **kwargs):
        self.color, self.bg_color, self.wrap = color, bg, wrap
        super().__init__(master, text=text, fg=resolve(color), bg=resolve(bg),
                         font=(FastLabel.family, -round(size * _Themed.scaling), weight),
                         anchor="w", justify="left", bd=0, padx=0, pady=0, highlightthickness=0,
                         wraplength=round(wrap * _Themed.scaling), **kwargs)
        _Themed.all_labels.append(self)

    def apply_theme(self):
        self.configure(fg=resolve(self.color), bg=resolve(self.bg_color))

    def set_color(self, color):
        self.color = color
        self.configure(fg=resolve(color))

    def set_wrap(self, wrap):
        if wrap != self.wrap:
            self.wrap = wrap
            self.configure(wraplength=round(wrap * _Themed.scaling))


# --------------------------------------------------------------------------
# Animation
# --------------------------------------------------------------------------

def linear(t):
    return t


def ease_out_cubic(t):
    """Starts fast, slows down at the end - feels natural for things sliding into place."""
    return 1 - (1 - t) ** 3


def ease_in_out(t):
    """Slow start, fast middle, slow end."""
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def animate(widget, duration_ms, on_step, on_done=None, easing=ease_out_cubic):
    """Call on_step(progress) about 60 times a second, with progress going 0 → 1.

    The timer runs on the main window (widget._root()), not on `widget` itself: if a
    temporary window (an overlay, the toast) closed itself at the end of its own
    animation, Tkinter would then try to clean up a timer on a window that no longer
    exists - which raises an error."""
    start = time.perf_counter()
    root = widget._root()

    def tick():
        try:
            if not widget.winfo_exists():   # the widget was closed meanwhile
                return
        except tkinter.TclError:
            return
        t = min(1.0, (time.perf_counter() - start) * 1000 / duration_ms)
        on_step(easing(t))
        if t < 1.0:
            root.after(16, tick)
        elif on_done:
            on_done()

    tick()


def fast_labels_in(widget):
    """All FastLabels inside a widget (including the widget itself)."""
    found = [widget] if isinstance(widget, FastLabel) else []
    for child in widget.winfo_children():
        found += fast_labels_in(child)
    return found


def fade_in(widget, duration_ms=360):
    """Fade every text inside `widget` in from its background colour."""
    labels = fast_labels_in(widget)
    if not labels:
        return

    def step(t):
        cache = {}      # many labels share the same colours - only mix each pair once
        for label in labels:
            key = (resolve(label.bg_color), resolve(label.color))
            if key not in cache:
                cache[key] = blend(key[0], key[1], t)
            label.configure(fg=cache[key])

    def done():
        for label in labels:
            if label.winfo_exists():
                label.configure(fg=resolve(label.color))

    step(0)
    animate(widget, duration_ms, step, done)


# --------------------------------------------------------------------------
# Smooth scrolling
# --------------------------------------------------------------------------

class SmoothScrollFrame(ctk.CTkScrollableFrame):
    """A CTkScrollableFrame where the mouse wheel glides smoothly instead of jumping.

    Each frame moves at most MAX_STEP pixels and then forces a full redraw.
    Moving in small steps like this prevents "ghosting" (old copies of the
    cards staying on screen) when you scroll very fast.
    """

    PIXELS_PER_NOTCH = 100   # how far one click of the mouse wheel scrolls
    MAX_STEP = 45            # most pixels moved in one frame
    MAX_BACKLOG = 900        # fast spinning can't queue up more than this

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._distance_left = 0.0     # pixels we still need to scroll
        self._gliding = False

    # CustomTkinter calls this for every mouse-wheel movement; we replace its
    # "jump" behaviour with a glide.
    def _mouse_wheel_all(self, event):
        if not self._check_if_valid_scroll(event.widget):
            return
        if self._parent_canvas.yview() == (0.0, 1.0):    # everything fits, nothing to scroll
            return
        self._distance_left += -event.delta / 120 * self.PIXELS_PER_NOTCH
        self._distance_left = max(-self.MAX_BACKLOG, min(self.MAX_BACKLOG, self._distance_left))
        if not self._gliding:
            self._gliding = True
            self._glide()

    def _glide(self):
        step = self._distance_left * 0.2              # move 20% of what's left each frame...
        step = max(-self.MAX_STEP, min(self.MAX_STEP, step))   # ...but never too much at once
        if abs(step) < 1:
            step = self._distance_left
        pixels = int(round(step))
        top, bottom = self._parent_canvas.yview()
        at_edge = (pixels < 0 and top <= 0) or (pixels > 0 and bottom >= 1)
        if pixels == 0 or at_edge:
            self._distance_left = 0
            self._gliding = False
            return
        self._parent_canvas.yview_scroll(pixels, "units")   # 1 unit = 1 pixel on Windows
        self._parent_canvas.update_idletasks()               # redraw everything now -> no ghosting
        self._distance_left -= pixels
        self.after(16, self._glide)

    def scroll_to_top(self):
        self._distance_left = 0
        self._parent_canvas.yview_moveto(0)


# --------------------------------------------------------------------------
# Tabs with a sliding underline
# --------------------------------------------------------------------------

class TabSwitcher(FastFrame):
    """Text tabs with an underline that stretches and slides to the tab you click."""

    def __init__(self, master, tabs, command, size, text_color, muted_color, indicator_color, bg, gap=30):
        super().__init__(master, bg=bg)
        self.command = command
        self.text_color, self.muted_color = text_color, muted_color
        self.selected = None
        self.indicator_x, self.indicator_w = 0.0, 0.0

        self.row = FastFrame(self, bg=bg)
        self.row.pack(anchor="w", pady=(0, 10))
        self.labels = {}
        # tabs is a list of (internal name, text shown) - e.g. ("Health", "Stan")
        for i, (name, shown) in enumerate(tabs):
            label = FastLabel(self.row, text=shown, size=size, weight="bold", color=muted_color, bg=bg,
                              cursor="hand2")
            label.pack(side="left", padx=(0 if i == 0 else gap, 0))
            label.bind("<Button-1>", lambda e, n=name: self.command(n))
            label.bind("<Enter>", lambda e, n=name: self._hover(n, True))
            label.bind("<Leave>", lambda e, n=name: self._hover(n, False))
            label.bind("<Configure>", lambda e: self._snap_to_selected(), add="+")   # re-measure when text resizes
            self.labels[name] = label

        self.indicator = ctk.CTkFrame(self, height=3, width=10, corner_radius=2, fg_color=indicator_color,
                                      bg_color=bg)
        self.row.bind("<Configure>", lambda e: self._snap_to_selected())

    def _geometry_of(self, name):
        """Where a tab's text is, in the same units CustomTkinter uses for place()."""
        label, s = self.labels[name], FastLabel.scaling
        return (self.row.winfo_x() + label.winfo_x()) / s, label.winfo_width() / s

    def _place_indicator(self, x, width):
        self.indicator_x, self.indicator_w = x, width
        self.indicator.configure(width=max(4, width))
        self.indicator.place(x=x, rely=1.0, anchor="sw")

    def _snap_to_selected(self):
        if self.selected and not getattr(self, "_animating", False):
            self._place_indicator(*self._geometry_of(self.selected))

    def _hover(self, name, inside):
        if name != self.selected:
            label = self.labels[name]
            label.configure(fg=blend(self.muted_color, self.text_color, 0.65) if inside
                            else resolve(self.muted_color))

    def select(self, name, animated=True):
        old = self.selected
        self.selected = name
        for n, label in self.labels.items():   # remember the final colours (used after theme changes)
            label.color = self.text_color if n == name else self.muted_color
        self.update_idletasks()
        x_to, w_to = self._geometry_of(name)
        if not animated or old is None:
            for label in self.labels.values():
                label.configure(fg=resolve(label.color))
            self._place_indicator(x_to, w_to)
            return

        left_from, right_from = self.indicator_x, self.indicator_x + self.indicator_w
        left_to, right_to = x_to, x_to + w_to
        moving_right = left_to > left_from

        def step(t):
            # The leading edge moves first and the trailing edge catches up,
            # so the underline stretches like a rubber band.
            lead = ease_out_cubic(min(1.0, t * 1.35))
            lag = ease_in_out(t)
            if moving_right:
                left, right = left_from + (left_to - left_from) * lag, right_from + (right_to - right_from) * lead
            else:
                left, right = left_from + (left_to - left_from) * lead, right_from + (right_to - right_from) * lag
            self._place_indicator(left, right - left)
            fade = ease_out_cubic(t)
            self.labels[name].configure(fg=blend(self.muted_color, self.text_color, fade))
            self.labels[old].configure(fg=blend(self.text_color, self.muted_color, fade))

        def done():
            self._animating = False
            for label in self.labels.values():
                label.configure(fg=resolve(label.color))
            self._snap_to_selected()

        self._animating = True
        animate(self, 380, step, done, easing=linear)


# --------------------------------------------------------------------------
# Pop-up message
# --------------------------------------------------------------------------

class Toast:
    """A small message near the bottom of the app ("Copied!") that fades in and out.

    It's its own little floating window instead of a widget inside the app: a widget
    lying on top of a scrolling list disturbs how Windows scrolls it (you'd see a tear
    line at the message's height)."""

    def __init__(self, app, bg, fg, family="Segoe UI"):
        self.app, self.bg, self.fg, self.family = app, bg, fg, family
        self.window = None
        self.label = None
        self._hide_job = None
        self._fade_id = 0          # bumps on every fade, so an older fade stops when a newer one starts

    def _create(self):
        s = _Themed.scaling
        self.window = tkinter.Toplevel(self.app)
        self.window.withdraw()
        self.window.overrideredirect(True)          # no title bar or border
        self.label = tkinter.Label(self.window, font=(self.family, -round(15 * s), "bold"),
                                   padx=round(22 * s), pady=round(10 * s), bd=0)
        self.label.pack()
        try:   # rounded corners (Windows 11); on older Windows the corners just stay square
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.window.winfo_id())
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), 4)
        except Exception:
            pass

    def _fade(self, start, end, duration_ms, on_done=None):
        self._fade_id += 1
        my_id = self._fade_id

        def step(t):
            if my_id == self._fade_id:
                self.window.attributes("-alpha", start + (end - start) * t)

        def done():
            if my_id == self._fade_id and on_done:
                on_done()

        animate(self.window, duration_ms, step, done)

    def show(self, text, duration_ms=2000):
        if self.window is None or not self.window.winfo_exists():
            self._create()
        self.label.configure(text=text, bg=resolve(self.bg), fg=resolve(self.fg))   # current theme colours
        self.window.update_idletasks()
        w, h = self.label.winfo_reqwidth(), self.label.winfo_reqheight()
        x = self.app.winfo_rootx() + (self.app.winfo_width() - w) // 2
        y = self.app.winfo_rooty() + self.app.winfo_height() - h - round(40 * _Themed.scaling)
        self.window.geometry(f"{w}x{h}+{x}+{y}")
        self.window.transient(self.app)
        if self.app.attributes("-topmost"):
            self.window.attributes("-topmost", True)
        if self.window.state() == "withdrawn":
            self.window.attributes("-alpha", 0.0)
            self.window.deiconify()
        self._fade(float(self.window.attributes("-alpha")), 1.0, 160)
        if self._hide_job:
            self.app.after_cancel(self._hide_job)
        self._hide_job = self.app.after(duration_ms, self.hide)

    def hide(self):
        self._hide_job = None
        if self.window is not None and self.window.winfo_exists():
            self._fade(float(self.window.attributes("-alpha")), 0.0, 200, on_done=self.window.withdraw)
