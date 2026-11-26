"""
canvas_list.py - a scrollable list where everything is drawn on ONE canvas.

Why: in Tkinter on Windows every label, button and frame is its own little window.
When a list made of hundreds of them scrolls, Windows repaints them one after another,
and you see half-moved, doubled text ("ghosting"). A tkinter Canvas instead draws
everything into an off-screen picture and puts it on screen in one go - so scrolling
a canvas can't ghost.

So the cards, text, buttons, tiles and "Show details" links are all canvas items:
  CanvasList      the scrollable canvas (+ scrollbar, smooth mouse wheel, fade-in)
  HeadingBlock    a small section title ("NEEDS ATTENTION  9")
  CardBlock       one health check result
  OverviewBlock   the "At a glance" tiles
  SpecBlock       one section of specs (label / value rows)
  SkeletonBlock   a grey placeholder card while loading
  MessageBlock    a simple card with a title and a message (e.g. errors)
Each block has draw(list, left, right, y): it draws itself starting at height y
and returns the height where it ends.

Layering rule: canvas items drawn later appear on top. Backgrounds (cards, boxes,
tiles, buttons) are drawn AFTER their text (because only then do we know how tall
they must be) and are then moved underneath with `below=<first item they hold>`.
"""

import tkinter

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

import theme as T
from ui_effects import FastFrame, FastLabel, animate, blend, resolve


def S(value):
    """Scale a size for Windows display scaling (125%, 150%, ...)."""
    return round(value * FastLabel.scaling)


def font(size, weight="normal"):
    return (T.FONT_FAMILY, -S(size), weight)


# --------------------------------------------------------------------------
# Smooth rounded corners
# --------------------------------------------------------------------------

_corner_cache = {}


def corner_images(radius, fill, border):
    """Four small, smoothly anti-aliased corner pictures (top-left, top-right,
    bottom-left, bottom-right) for a rounded box. Cached, so each is made only once."""
    key = (radius, fill, border)
    if key not in _corner_cache:
        if len(_corner_cache) > 200:
            _corner_cache.clear()
        ss, size = 4, radius * 2                      # draw 4x bigger, then shrink = smooth edges
        img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        if border:
            draw.ellipse([0, 0, size * ss - 1, size * ss - 1], fill=border)
            draw.ellipse([ss, ss, size * ss - 1 - ss, size * ss - 1 - ss], fill=fill)
        else:
            draw.ellipse([0, 0, size * ss - 1, size * ss - 1], fill=fill)
        img = img.resize((size, size), Image.LANCZOS)
        r = radius
        parts = [img.crop(box) for box in ((0, 0, r, r), (r, 0, size, r), (0, r, r, size), (r, r, size, size))]
        _corner_cache[key] = tuple(ImageTk.PhotoImage(p) for p in parts)
    return _corner_cache[key]


# --------------------------------------------------------------------------
# The list
# --------------------------------------------------------------------------

class CanvasList(FastFrame):
    instances = []        # every list, so they can all be redrawn when the theme changes

    PIXELS_PER_NOTCH = 110
    MAX_STEP = 60

    def __init__(self, master):
        super().__init__(master, bg=T.BACKGROUND)
        self.canvas = tkinter.Canvas(self, bg=resolve(T.BACKGROUND), highlightthickness=0, bd=0,
                                     yscrollincrement=1)
        self.scrollbar = ctk.CTkScrollbar(self, command=self.canvas.yview, fg_color=T.BACKGROUND,
                                          bg_color=T.BACKGROUND, button_color=T.BORDER_STRONG,
                                          button_hover_color=T.MUTED)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.blocks = []
        self.width = 0
        self.group_of = {}        # (text colour, background) -> tag shared by every text with those colours
        self.colors_of = {}       # that tag -> (text colour, background)
        self.boxes = {}           # box tag -> (corner image ids, radius, border colour)
        self.skeleton_items = []
        self._tag_counter = 0
        self._relayout_job = None
        self._distance_left = 0.0
        self._gliding = False

        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind_all("<MouseWheel>", self._on_wheel, add="+")
        CanvasList.instances.append(self)

    # ------------------------------------------------------------ content

    def set_blocks(self, blocks, fade=False):
        self.blocks = blocks
        self._distance_left = 0
        self.canvas.yview_moveto(0)
        self.relayout()
        if fade:
            self.fade_in()

    def relayout(self):
        """Redraw every block (after a resize, a theme change or opening details).
        The scroll position is kept."""
        c = self.canvas
        current = c.winfo_width()          # read it directly - resize events may still be on their way
        if current > 1:
            self.width = current
        if self.width <= 1:                # not on screen yet; it will be drawn once it is
            return
        offset = c.canvasy(0)
        c.delete("all")
        self.group_of.clear()
        self.colors_of.clear()
        self.boxes.clear()
        self.skeleton_items = []
        c.configure(bg=resolve(T.BACKGROUND))
        left, right = S(12), self.width - S(12)
        y = S(4)
        for block in self.blocks:
            y = block.draw(self, left, right, y)
        total = y + S(16)
        c.configure(scrollregion=(0, 0, self.width, total))
        c.yview_moveto(offset / total if offset > 0 else 0)

    def _on_configure(self, event):
        if event.width != self.width:
            self.width = event.width
            if self._relayout_job:
                self.after_cancel(self._relayout_job)
            self._relayout_job = self.after(60, self._relayout_now)

    def _relayout_now(self):
        self._relayout_job = None
        self.relayout()

    # ------------------------------------------------------------ drawing helpers (used by blocks)

    def new_tag(self, prefix):
        self._tag_counter += 1
        return f"{prefix}{self._tag_counter}"

    def text(self, x, y, text, size, weight="normal", color=T.TEXT, bg=T.CARD, width=0, anchor="nw"):
        """Draw text. width > 0 makes it wrap onto several lines."""
        key = (color if isinstance(color, str) else tuple(color), tuple(bg))
        if key not in self.group_of:
            tag = f"col{len(self.group_of)}"
            self.group_of[key] = tag
            self.colors_of[tag] = key
        return self.canvas.create_text(x, y, text=text, font=font(size, weight), fill=resolve(color),
                                       anchor=anchor, width=max(0, int(width)),
                                       tags=("text", self.group_of[key]))

    def bottom(self, item):
        """Lowest pixel of an item (works for empty text too)."""
        box = self.canvas.bbox(item)
        return box[3] if box else self.canvas.coords(item)[1]

    def right_edge(self, item):
        box = self.canvas.bbox(item)
        return box[2] if box else self.canvas.coords(item)[0]

    def box(self, x0, y0, x1, y1, radius, fill, border=None, below=None):
        """A rounded rectangle: 3 rectangles, 4 smooth corner pictures and (optionally) 4 border lines.
        below=item moves it underneath that item."""
        c = self.canvas
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        r = max(1, min(int(radius), (x1 - x0) // 2, (y1 - y0) // 2))
        f, b = resolve(fill), resolve(border) if border else None
        tag = self.new_tag("box")
        for rect in ((x0 + r, y0, x1 - r, y1), (x0, y0 + r, x0 + r, y1 - r), (x1 - r, y0 + r, x1, y1 - r)):
            c.create_rectangle(*rect, fill=f, outline="", tags=(tag, tag + "f"))
        if b:
            for line in ((x0 + r, y0, x1 - r, y0), (x0 + r, y1 - 1, x1 - r, y1 - 1),
                         (x0, y0 + r, x0, y1 - r), (x1 - 1, y0 + r, x1 - 1, y1 - r)):
                c.create_line(*line, fill=b, tags=(tag, tag + "b"))
        corners = ((x0, y0, "nw"), (x1, y0, "ne"), (x0, y1, "sw"), (x1, y1, "se"))
        ids = [c.create_image(x, y, image=img, anchor=anchor, tags=(tag,))
               for (x, y, anchor), img in zip(corners, corner_images(r, f, b))]
        self.boxes[tag] = (ids, r, border)
        if below is not None:
            c.tag_lower(tag, below)
        return tag

    def recolor_box(self, tag, fill):
        """Change a box's fill colour (used for hover effects)."""
        if tag not in self.boxes:
            return
        ids, r, border = self.boxes[tag]
        f = resolve(fill)
        self.canvas.itemconfigure(tag + "f", fill=f)
        for item, img in zip(ids, corner_images(r, f, resolve(border) if border else None)):
            self.canvas.itemconfigure(item, image=img)

    def clickable(self, items, on_click, on_enter=None, on_leave=None):
        """Make canvas items react to the mouse: hand cursor, hover and click."""
        def enter(event):
            self.canvas.configure(cursor="hand2")
            if on_enter:
                on_enter()

        def leave(event):
            self.canvas.configure(cursor="")
            if on_leave:
                on_leave()

        for item in items:
            self.canvas.tag_bind(item, "<Enter>", enter)
            self.canvas.tag_bind(item, "<Leave>", leave)
            self.canvas.tag_bind(item, "<Button-1>", lambda event: on_click())

    # ------------------------------------------------------------ effects

    def fade_in(self, duration_ms=380, items=None):
        """Fade text in from its background colour.
        Without `items`, all texts fade - texts with the same colours share a tag, so each
        frame needs only a handful of updates. With `items`, only those texts fade."""
        if items is None:
            targets = [(tag, colors) for tag, colors in self.colors_of.items()]
        else:
            targets = []
            for item in items:
                group = next((t for t in self.canvas.gettags(item) if t.startswith("col")), None)
                if group:
                    targets.append((item, self.colors_of[group]))

        def step(t):
            for target, (color, bg) in targets:
                self.canvas.itemconfigure(target, fill=blend(bg, color, t))

        step(0)
        animate(self, duration_ms, step)

    def pulse(self, amount):
        """Breathing colour for the loading placeholders (amount goes 0 → 1 → 0)."""
        if self.skeleton_items:
            color = blend(T.SUBTLE, T.BORDER, amount)
            for item in self.skeleton_items:
                self.canvas.itemconfigure(item, fill=color)

    # ------------------------------------------------------------ smooth scrolling

    def _on_wheel(self, event):
        # bind_all sends every wheel event to every list - only react if the mouse is over this one.
        if self.winfo_containing(event.x_root, event.y_root) is not self.canvas:
            return
        if self.canvas.yview() == (0.0, 1.0):          # everything fits, nothing to scroll
            return
        self._distance_left += -event.delta / 120 * self.PIXELS_PER_NOTCH
        self._distance_left = max(-1200, min(1200, self._distance_left))
        if not self._gliding:
            self._gliding = True
            self._glide()

    def _glide(self):
        step = max(-self.MAX_STEP, min(self.MAX_STEP, self._distance_left * 0.22))
        if abs(step) < 1:
            step = self._distance_left
        pixels = int(round(step))
        top, bottom = self.canvas.yview()
        if pixels == 0 or (pixels < 0 and top <= 0) or (pixels > 0 and bottom >= 1):
            self._distance_left = 0
            self._gliding = False
            return
        self.canvas.yview_scroll(pixels, "units")      # 1 unit = 1 pixel (yscrollincrement=1)
        self.canvas.update_idletasks()                 # draw the strip that just scrolled into view right away
        self._distance_left -= pixels
        self.after(16, self._glide)


# --------------------------------------------------------------------------
# Blocks
# --------------------------------------------------------------------------

class HeadingBlock:
    def __init__(self, text, count=None):
        self.text = text.upper() + (f"   {count}" if count is not None else "")

    def draw(self, L, left, right, y):
        item = L.text(left + S(4), y + S(20), self.text, 13, "bold", T.MUTED, bg=T.BACKGROUND)
        return L.bottom(item) + S(6)


class SkeletonBlock:
    """A grey placeholder card shown while loading. Its bars 'breathe' (see CanvasList.pulse)."""

    def __init__(self, index):
        self.index = index

    def draw(self, L, left, right, y):
        top, bottom = y + S(7), y + S(7) + S(112)
        L.box(left, top, right, bottom, S(14), T.CARD, T.BORDER)
        width = right - left
        bars = ((top + S(36), S(180 + 40 * (self.index % 3)), S(16)),
                (top + S(70), int(width * (0.55 - 0.08 * (self.index % 2))), S(12)))
        for bar_y, bar_w, thickness in bars:
            item = L.canvas.create_line(left + S(32), bar_y, left + S(32) + bar_w, bar_y, width=thickness,
                                        capstyle="round", fill=resolve(T.SUBTLE))
            L.skeleton_items.append(item)
        return bottom + S(7)


class MessageBlock:
    def __init__(self, title, message):
        self.title, self.message = title, message

    def draw(self, L, left, right, y):
        top = y + S(7)
        pad = S(26)
        title = L.text(left + pad, top + S(20), self.title, 19, "bold")
        message = L.text(left + pad, L.bottom(title) + S(4), self.message, 15, color=T.SECONDARY,
                         width=right - left - 2 * pad)
        bottom = L.bottom(message) + S(20)
        L.box(left, top, right, bottom, S(14), T.CARD, T.BORDER, below=title)
        return bottom + S(7)


class CardBlock:
    """One health check result: dot, title, status, summary, 'How to fix' box, details link."""

    def __init__(self, result, on_action):
        self.result = result
        self.on_action = on_action        # on_action(target, button text)
        self.details_open = False
        self.details_item = None

    def toggle_details(self, L):
        self.details_open = not self.details_open
        L.relayout()
        if self.details_open and self.details_item:
            L.fade_in(300, items=[self.details_item])

    def draw(self, L, left, right, y):
        r = self.result
        style = T.STATUS_STYLE[r.status]
        c = L.canvas
        top = y + S(7)
        pad = S(24)
        text_x = left + pad + S(26)
        text_right = right - pad

        # Title first: it's this card's first (lowest) item, so the card background goes under it.
        title = L.text(text_x, top + S(20), r.title, 19, "bold")
        title_box = c.bbox(title)
        middle = (title_box[1] + title_box[3]) / 2
        L.text(left + pad, middle, "●", 14, color=style["color"], anchor="w")
        L.text(text_right, middle, style["label"], 14, "bold", style["color"], anchor="e")
        summary = L.text(text_x, L.bottom(title) + S(4), r.summary, 16, color=T.SECONDARY,
                         width=text_right - text_x)
        y_now = L.bottom(summary)

        # "How to fix" box: numbered steps and buttons that open the right Windows tool
        if r.fix or r.actions:
            box_top = y_now + S(16)
            inner_x = text_x + S(18)
            iy = box_top + S(14)
            first_inside = None
            if r.fix:
                heading = L.text(inner_x, iy, "How to fix", 15, "bold", bg=T.SUBTLE)
                first_inside = heading
                steps = "\n".join(f"{n}.  {step}" for n, step in enumerate(r.fix, start=1))
                steps_item = L.text(inner_x, L.bottom(heading) + S(6), steps, 15, bg=T.SUBTLE,
                                    width=text_right - inner_x - S(18))
                iy = L.bottom(steps_item)
            if r.actions:
                iy += S(12) if r.fix else 0
                bx = inner_x - S(2)
                for label, target in r.actions:
                    caption = L.text(bx + S(14), iy + S(18), label + "  ↗", 14, bg=T.CARD, anchor="w")
                    button = L.box(bx, iy, L.right_edge(caption) + S(14), iy + S(36), S(8), T.CARD,
                                   T.BORDER_STRONG, below=caption)
                    first_inside = first_inside or button     # the button's background is its lowest item
                    L.clickable([button, caption], lambda t=target, n=label: self.on_action(t, n),
                                on_enter=lambda b=button: L.recolor_box(b, T.BORDER),
                                on_leave=lambda b=button: L.recolor_box(b, T.CARD))
                    bx = L.right_edge(caption) + S(14) + S(8)
                iy += S(36)
            box_bottom = iy + S(16)
            L.box(text_x, box_top, text_right, box_bottom, S(10), T.SUBTLE, below=first_inside)
            y_now = box_bottom

        # "Show details" link - the technical text is only drawn while it's open
        self.details_item = None
        if r.details:
            toggle = L.text(text_x, y_now + S(14),
                            "Hide details   ▴" if self.details_open else "Show details   ▾", 15, color=T.MUTED)
            L.clickable([toggle], lambda: self.toggle_details(L),
                        on_enter=lambda: c.itemconfigure(toggle, fill=resolve(T.TEXT)),
                        on_leave=lambda: c.itemconfigure(toggle, fill=resolve(T.MUTED)))
            y_now = L.bottom(toggle)
            if self.details_open:
                self.details_item = L.text(text_x, y_now + S(8), "\n".join(f"•   {d}" for d in r.details), 15,
                                           color=T.SECONDARY, width=text_right - text_x)
                y_now = L.bottom(self.details_item)

        bottom = y_now + S(20)
        L.box(left, top, right, bottom, S(14), T.CARD, T.BORDER, below=title)
        return bottom + S(7)


class OverviewBlock:
    """'At a glance': the most important facts as clickable tiles, two per row."""

    def __init__(self, overview, on_copy):
        self.overview = overview
        self.on_copy = on_copy            # on_copy(text, message)

    def draw(self, L, left, right, y):
        top = y + S(7)
        pad = S(22)
        heading = L.text(left + S(26), top + S(20), "At a glance", 19, "bold")
        row_y = L.bottom(heading) + S(12)
        gap = S(12)
        tile_w = (right - left - 2 * pad - gap) / 2
        for start in range(0, len(self.overview), 2):
            drawn, row_bottom = [], row_y
            for col, (title, value, detail) in enumerate(self.overview[start:start + 2]):
                x0 = left + pad + col * (tile_w + gap)
                inner, width = x0 + S(18), tile_w - S(36)
                t = L.text(inner, row_y + S(14), title.upper(), 12, "bold", T.MUTED, bg=T.SUBTLE)
                v = L.text(inner, L.bottom(t) + S(3), value, 17, "bold", bg=T.SUBTLE, width=width)
                d = L.text(inner, L.bottom(v) + S(3), detail, 14, color=T.SECONDARY, bg=T.SUBTLE, width=width)
                drawn.append((x0, (t, v, d), title, value, detail))
                row_bottom = max(row_bottom, L.bottom(d) + S(14))
            for x0, items, title, value, detail in drawn:
                tile = L.box(x0, row_y, x0 + tile_w, row_bottom, S(11), T.SUBTLE, below=items[0])
                copy_text = f"{value} ({detail})" if detail else value
                L.clickable([tile, *items], lambda t=copy_text, n=title: self.on_copy(t, f"Copied {n.lower()}"),
                            on_enter=lambda b=tile: L.recolor_box(b, T.BORDER),
                            on_leave=lambda b=tile: L.recolor_box(b, T.SUBTLE))
            row_y = row_bottom + gap
        bottom = row_y - gap + S(20)
        L.box(left, top, right, bottom, S(14), T.CARD, T.BORDER, below=heading)
        return bottom + S(7)


class SpecBlock:
    """One section of the System tab: label / value rows. Click a value to copy it."""

    LABEL_WIDTH = 210

    def __init__(self, title, rows, on_copy):
        self.title, self.rows, self.on_copy = title, rows, on_copy

    def draw(self, L, left, right, y):
        c = L.canvas
        top = y + S(7)
        pad = S(26)
        heading = L.text(left + pad, top + S(20), self.title, 19, "bold")
        row_y = L.bottom(heading) + S(10)
        value_x = left + pad + S(self.LABEL_WIDTH)
        value_width = right - pad - value_x
        for label, value in self.rows:
            if value is None:        # sub-heading, e.g. one RAM stick
                sub = L.text(left + pad, row_y + S(10), label, 16, "bold")
                row_y = L.bottom(sub) + S(6)
                continue
            name = L.text(left + pad, row_y, label, 15, color=T.MUTED)
            val = L.text(value_x, row_y, str(value), 15, width=value_width)
            L.clickable([val], lambda v=str(value), n=label: self.on_copy(v, f"Copied {n}"),
                        on_enter=lambda i=val: c.itemconfigure(i, fill=resolve(T.LINK_HOVER)),
                        on_leave=lambda i=val: c.itemconfigure(i, fill=resolve(T.TEXT)))
            row_y = max(L.bottom(name), L.bottom(val)) + S(8)
        bottom = row_y + S(14)
        L.box(left, top, right, bottom, S(14), T.CARD, T.BORDER, below=heading)
        return bottom + S(7)
