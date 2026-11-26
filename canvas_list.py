"""
canvas_list.py - a scrollable list where everything is drawn on ONE canvas.

Why: in Tkinter on Windows every label, button and frame is its own little window.
When a list made of hundreds of them scrolls, Windows repaints them one after another,
and you can see half-moved, doubled text ("ghosting"). A tkinter Canvas draws
everything into an off-screen picture and shows it in one go - no ghosting.

So the cards, text, buttons, tiles and "Show details" links are all canvas items:
  CanvasList      the scrollable canvas (+ scrollbar, smooth wheel, hover outline, animations)
  DiagnosisBlock  the "Diagnosis" card: what to do, in order
  HeadingBlock    a small section title ("NEEDS ATTENTION  9")
  CardBlock       one health check result
  OverviewBlock   the "At a glance" tiles
  SpecBlock       one section of specs (label / value rows)
  LanguageBlock   the language setting (Settings tab)
  NoteBlock       a quiet card with one line of text
  SkeletonBlock   a grey placeholder card while loading
  MessageBlock    a card with a title and a message (e.g. errors)
Each block has draw(list, left, right, y): it draws itself starting at height y
and returns the height where it ends.

Layering rule: canvas items drawn later appear on top. Backgrounds (cards, boxes,
tiles, buttons) are drawn AFTER their text (only then do we know how tall they
must be) and are then moved underneath with `below=<first item they hold>`.

Item numbers: every canvas item gets an id number, and numbers only ever go up.
So "everything drawn after this card" is simply "every id above the card's last id" -
that's how the details animation knows which items to slide down.
"""

import tkinter

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

import theme as T
from i18n import LANGUAGES, t, tn
from ui_effects import FastFrame, FastLabel, animate, blend, resolve


def S(value):
    """Scale a size for Windows display scaling (125%, 150%, ...)."""
    return round(value * FastLabel.scaling)


def font(size, weight="normal"):
    return (T.FONT_FAMILY, -S(size), weight)


# --------------------------------------------------------------------------
# Smooth rounded corners (filled, and outline-only for the hover rings)
# --------------------------------------------------------------------------

_corner_cache = {}


def _quarters(img, r):
    size = r * 2
    parts = [img.crop(box) for box in ((0, 0, r, r), (r, 0, size, r), (0, r, r, size), (r, r, size, size))]
    return tuple(ImageTk.PhotoImage(p) for p in parts)


def _cache_room():
    if len(_corner_cache) > 400:      # animations create many colour steps - don't let the cache grow forever
        _corner_cache.clear()


def corner_images(radius, fill, border):
    """Four anti-aliased corner pictures (top-left, top-right, bottom-left, bottom-right)
    for a filled rounded box. Cached, so each is made only once."""
    key = ("fill", radius, fill, border)
    if key not in _corner_cache:
        _cache_room()
        ss, size = 4, radius * 2                      # draw 4x bigger, then shrink = smooth edges
        img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        if border:
            draw.ellipse([0, 0, size * ss - 1, size * ss - 1], fill=border)
            draw.ellipse([ss, ss, size * ss - 1 - ss, size * ss - 1 - ss], fill=fill)
        else:
            draw.ellipse([0, 0, size * ss - 1, size * ss - 1], fill=fill)
        _corner_cache[key] = _quarters(img.resize((size, size), Image.LANCZOS), radius)
    return _corner_cache[key]


def ring_corner_images(radius, color, width):
    """Corner pictures for an outline-only rounded rectangle (used by the hover rings)."""
    key = ("ring", radius, color, width)
    if key not in _corner_cache:
        _cache_room()
        ss, size = 4, radius * 2
        img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
        ImageDraw.Draw(img).ellipse([0, 0, size * ss - 1, size * ss - 1], outline=color, width=width * ss)
        _corner_cache[key] = _quarters(img.resize((size, size), Image.LANCZOS), radius)
    return _corner_cache[key]


class HoverTarget:
    def __init__(self, rect, radius, bg, ring, on_click, on_enter, on_leave, ring_size):
        self.rect, self.radius, self.bg, self.ring = rect, radius, bg, ring
        self.on_click, self.on_enter, self.on_leave = on_click, on_enter, on_leave
        self.ring_size = ring_size          # "large" for cards, "small" for buttons and tiles

    def contains(self, x, y):
        x0, y0, x1, y1 = self.rect
        return x0 <= x <= x1 and y0 <= y <= y1

    def area(self):
        x0, y0, x1, y1 = self.rect
        return (x1 - x0) * (y1 - y0)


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
        self.boxes = {}           # box tag -> its parts and size (see box())
        self.hover_targets = []
        self.hovered = None
        self.animating = False    # True while an expand/colour animation runs (clicks wait)
        self._ring_generation = 0
        self.skeleton_items = []
        self._tag_counter = 0
        self._relayout_job = None
        self._distance_left = 0.0
        self._gliding = False

        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self._set_hover(None))
        self.canvas.bind("<Button-1>", self._on_click)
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

    def last_id(self):
        """The newest canvas item number (items created later get bigger numbers)."""
        marker = self.canvas.create_line(0, 0, 0, 0)
        self.canvas.delete(marker)
        return marker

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
        self.hover_targets = []
        self.hovered = None
        c.configure(cursor="")
        self.skeleton_items = []
        c.configure(bg=resolve(T.BACKGROUND))
        left, right = S(14), self.width - S(14)
        y = S(4)
        for block in self.blocks:
            block.first_id = self.last_id()
            y = block.draw(self, left, right, y)
            block.last_id = self.last_id()
        total = y + S(18)
        c.configure(scrollregion=(0, 0, self.width, total))
        c.yview_moveto(offset / total if offset > 0 else 0)
        # When everything fits, make the scrollbar blend into the background (removing it
        # would change the width and make the content jump).
        fits = total <= c.winfo_height()
        self.scrollbar.configure(button_color=T.BACKGROUND if fits else T.BORDER_STRONG,
                                 button_hover_color=T.BACKGROUND if fits else T.MUTED)
        self.refresh_hover()

    def _on_configure(self, event):
        if event.width != self.width:
            self.width = event.width
            if self._relayout_job:
                self.after_cancel(self._relayout_job)
            self._relayout_job = self.after(60, self._relayout_now)

    def _relayout_now(self):
        self._relayout_job = None
        if self.animating:                  # an animation is running - try again right after it
            self._relayout_job = self.after(120, self._relayout_now)
        else:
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

    def colors(self, item):
        """(text colour, background) of a text item."""
        group = next((tag for tag in self.canvas.gettags(item) if tag.startswith("col")), None)
        return self.colors_of.get(group, (T.TEXT, T.CARD))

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
        rects = [c.create_rectangle(*rect, fill=f, outline="", tags=(tag,))
                 for rect in self._rect_coords(x0, y0, x1, y1, r)]
        lines = [c.create_line(*line, fill=b, tags=(tag,)) for line in self._line_coords(x0, y0, x1, y1, r)] if b else []
        corners = ((x0, y0, "nw"), (x1, y0, "ne"), (x0, y1, "sw"), (x1, y1, "se"))
        corner_ids = [c.create_image(x, y, image=img, anchor=anchor, tags=(tag,))
                      for (x, y, anchor), img in zip(corners, corner_images(r, f, b))]
        self.boxes[tag] = {"rects": rects, "lines": lines, "corners": corner_ids,
                           "geom": [x0, y0, x1, y1, r], "fill": f, "border": b}
        if below is not None:
            c.tag_lower(tag, below)
        return tag

    @staticmethod
    def _rect_coords(x0, y0, x1, y1, r):
        return ((x0 + r, y0, x1 - r, y1), (x0, y0 + r, x0 + r, y1 - r), (x1 - r, y0 + r, x1, y1 - r))

    @staticmethod
    def _line_coords(x0, y0, x1, y1, r):
        return ((x0 + r, y0, x1 - r, y0), (x0 + r, y1 - 1, x1 - r, y1 - 1),
                (x0, y0 + r, x0, y1 - r), (x1 - 1, y0 + r, x1 - 1, y1 - r))

    def recolor_box(self, tag, fill, border=None):
        """Change a box's colours (hover effects, colour animations). Colours may be pairs or '#rrggbb'."""
        if tag not in self.boxes:
            return
        part = self.boxes[tag]
        part["fill"] = resolve(fill)
        if border is not None and part["lines"]:
            part["border"] = resolve(border)
            for line in part["lines"]:
                self.canvas.itemconfigure(line, fill=part["border"])
        for rect in part["rects"]:
            self.canvas.itemconfigure(rect, fill=part["fill"])
        r = part["geom"][4]
        for item, img in zip(part["corners"], corner_images(r, part["fill"], part["border"])):
            self.canvas.itemconfigure(item, image=img)

    def set_box_bottom(self, tag, y1):
        """Move a box's bottom edge (used to grow/shrink a card smoothly)."""
        part = self.boxes[tag]
        x0, y0, x1, _, r = part["geom"]
        y1 = int(max(y1, y0 + 2 * r))
        part["geom"][3] = y1
        for item, coords in zip(part["rects"], self._rect_coords(x0, y0, x1, y1, r)):
            self.canvas.coords(item, *coords)
        for item, coords in zip(part["lines"], self._line_coords(x0, y0, x1, y1, r)):
            self.canvas.coords(item, *coords)
        self.canvas.coords(part["corners"][2], x0, y1)
        self.canvas.coords(part["corners"][3], x1, y1)

    def hover_target(self, rect, radius=0, bg=T.BACKGROUND, ring=True, on_click=None, on_enter=None,
                     on_leave=None, ring_size="small"):
        """Register an area that reacts to the mouse (outline, hover colours, clicks)."""
        self.hover_targets.append(HoverTarget(tuple(int(v) for v in rect), int(radius), bg, ring,
                                              on_click, on_enter, on_leave, ring_size))

    # ------------------------------------------------------------ hover & click

    def _target_at(self, x, y):
        inside = [target for target in self.hover_targets if target.contains(x, y)]
        return min(inside, key=HoverTarget.area) if inside else None

    def _on_motion(self, event):
        if not self.animating:
            self._set_hover(self._target_at(self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)))

    def refresh_hover(self):
        """Re-check what's under the mouse (after scrolling, redrawing or an animation)."""
        if self.animating:
            return
        try:
            px, py = self.winfo_pointerxy()
            if self.winfo_containing(px, py) is not self.canvas:
                self._set_hover(None)
                return
            x = self.canvas.canvasx(px - self.canvas.winfo_rootx())
            y = self.canvas.canvasy(py - self.canvas.winfo_rooty())
            self._set_hover(self._target_at(x, y))
        except (tkinter.TclError, KeyError):
            pass

    def _set_hover(self, target):
        if target is self.hovered:
            return
        old, self.hovered = self.hovered, target
        self._ring_generation += 1
        self.canvas.delete("hover_ring")
        if old and old.on_leave:
            old.on_leave()
        if target:
            if target.ring:
                self._draw_ring(target)
            if target.on_enter:
                target.on_enter()
        self.canvas.configure(cursor="hand2" if target and target.on_click else "")

    def _draw_ring(self, target):
        """A soft glow around the hovered element (a clear inner ring and a faint outer one),
        fading in quickly."""
        c = self.canvas
        if target.ring_size == "large":
            rings = ((S(3), 2, 0.42), (S(6), 3, 0.14))     # (distance from the edge, line width, strength)
        else:
            rings = ((S(2), 2, 0.50), (S(4), 2, 0.16))
        x0, y0, x1, y1 = target.rect
        parts = []
        for distance, width, strength in rings:
            r = target.radius + distance
            ax0, ay0, ax1, ay1 = x0 - distance, y0 - distance, x1 + distance, y1 + distance
            half = width / 2
            start = resolve(target.bg)
            lines = [c.create_line(*line, fill=start, width=width, tags=("hover_ring",))
                     for line in ((ax0 + r, ay0 + half, ax1 - r, ay0 + half), (ax0 + r, ay1 - half, ax1 - r, ay1 - half),
                                  (ax0 + half, ay0 + r, ax0 + half, ay1 - r), (ax1 - half, ay0 + r, ax1 - half, ay1 - r))]
            corners = [c.create_image(x, y, image=img, anchor=anchor, tags=("hover_ring",))
                       for (x, y, anchor), img in zip(((ax0, ay0, "nw"), (ax1, ay0, "ne"), (ax0, ay1, "sw"),
                                                       (ax1, ay1, "se")), ring_corner_images(r, start, width))]
            parts.append((lines, corners, r, width, strength))

        generation = self._ring_generation

        def step(progress):
            if generation != self._ring_generation:      # the mouse moved on - this ring is gone
                return
            for lines, corners, r, width, strength in parts:
                color = blend(target.bg, T.HOVER_GLOW, strength * progress)
                for line in lines:
                    c.itemconfigure(line, fill=color)
                for item, img in zip(corners, ring_corner_images(r, color, width)):
                    c.itemconfigure(item, image=img)

        animate(self, 130, step)

    def _on_click(self, event):
        if self.animating:
            return
        target = self._target_at(self.canvas.canvasx(event.x), self.canvas.canvasy(event.y))
        if target and target.on_click:
            target.on_click()

    # ------------------------------------------------------------ effects

    def fade_in(self, duration_ms=380, items=None):
        """Fade text in from its background colour.
        Without `items`, all texts fade - texts with the same colours share a tag, so each
        frame needs only a handful of updates. With `items`, only those texts fade."""
        if items is None:
            targets = list(self.colors_of.items())
        else:
            targets = [(item, self.colors(item)) for item in items]

        def step(progress):
            for target, (color, bg) in targets:
                self.canvas.itemconfigure(target, fill=blend(bg, color, progress))

        step(0)
        animate(self, duration_ms, step)

    def slide_details(self, block, opening, on_done=None, duration_ms=300):
        """Smoothly grow (or shrink) a card while its details appear (or disappear):
        the card's bottom edge moves, everything below slides along, and each detail
        line fades in as the card's edge passes it."""
        c = self.canvas
        self._set_hover(None)
        self.animating = True
        height = block.details_height
        card = block.card_box
        open_bottom = self.boxes[card]["geom"][3]

        c.dtag("sliding", "sliding")
        for item in c.find_all():                   # everything drawn after this card
            if item > block.last_id:
                c.addtag_withtag("sliding", item)
        rows = [(row["panel"], row["bottom"], [(item, self.colors(item)[0]) for item in row["items"]])
                for row in block.details_rows]
        moved = [0.0]

        def apply(shrink):
            """shrink = how much shorter than fully open the card is right now."""
            delta = -shrink - moved[0]
            if delta:
                c.move("sliding", 0, delta)
                moved[0] += delta
            card_bottom = open_bottom - shrink
            self.set_box_bottom(card, card_bottom)
            inner_bottom = card_bottom - S(18)
            for panel, row_bottom, texts in rows:
                # each row (its panel and text) appears as the card's edge passes it
                visible = max(0.0, min(1.0, (inner_bottom - row_bottom) / S(20) + 1))
                if visible <= 0:
                    c.itemconfigure(panel, state="hidden")
                    for item, _ in texts:
                        c.itemconfigure(item, state="hidden")
                    continue
                c.itemconfigure(panel, state="normal")
                self.recolor_box(panel, blend(T.CARD, T.SUBTLE, visible))
                for item, color in texts:
                    c.itemconfigure(item, state="normal", fill=blend(T.CARD, color, visible))

        def step(progress):
            apply(height * (1 - progress) if opening else height * progress)

        def done():
            c.dtag("sliding", "sliding")
            self.animating = False
            if on_done:
                on_done()
            self.refresh_hover()

        animate(self, duration_ms, step, done)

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
            self.refresh_hover()                       # the content moved under the mouse
            return
        self.canvas.yview_scroll(pixels, "units")      # 1 unit = 1 pixel (yscrollincrement=1)
        self.canvas.update_idletasks()                 # draw the strip that just scrolled into view right away
        self._distance_left -= pixels
        self.after(16, self._glide)


# --------------------------------------------------------------------------
# Spacing used by the blocks (in unscaled pixels)
# --------------------------------------------------------------------------

CARD_MARGIN = 9        # space above and below every card
CARD_PAD = 26          # space between a card's edge and its content
PANEL_PAD_X = 14       # space between a text panel's edge and its text (left/right)
PANEL_PAD_Y = 9        # ... (top/bottom)
PANEL_RADIUS = 8


def panel(L, x0, y0, x1, draw_content, fill):
    """Draw some content, then a soft rounded panel behind it.

    draw_content(x, y, width) draws inside the panel and returns (lowest item, bottom).
    "Lowest item" is whatever sits at the bottom of the content's layers - the panel
    is placed right under it. Returns (panel tag, panel bottom)."""
    lowest, bottom = draw_content(x0 + S(PANEL_PAD_X), y0 + S(PANEL_PAD_Y), x1 - x0 - 2 * S(PANEL_PAD_X))
    y1 = bottom + S(PANEL_PAD_Y)
    return L.box(x0, y0, x1, y1, S(PANEL_RADIUS), fill, below=lowest), y1


def text_panel(L, x0, y0, x1, text, size, color, fill, weight="normal"):
    """One wrapped text in its own panel. Returns (panel tag, text item, bottom)."""
    holder = []

    def content(x, y, width):
        item = L.text(x, y, text, size, weight, color=color, bg=fill, width=width)
        holder.append(item)
        return item, L.bottom(item)

    tag, bottom = panel(L, x0, y0, x1, content, fill)
    return tag, holder[0], bottom


def panel_rows(L, x0, x1, y, lines, marker, size, color, fill, gap):
    """A list (numbered steps or bullet points) with every item in its own panel, a fixed
    column for the number/bullet so wrapped lines line up, and a gap between panels.
    Returns (rows, bottom); each row is {"panel", "items", "bottom"}."""
    rows, top = [], y
    indent = S(26)
    for i, line in enumerate(lines, start=1):
        items = []

        def content(x, cy, width, i=i, line=line, items=items):
            mark = L.text(x, cy, marker(i), size, color=color, bg=fill)
            body = L.text(x + indent, cy, line, size, color=color, bg=fill, width=width - indent)
            items += [mark, body]
            return mark, max(L.bottom(mark), L.bottom(body))

        tag, bottom = panel(L, x0, top, x1, content, fill)
        rows.append({"panel": tag, "items": items, "bottom": bottom})
        top = bottom + S(gap)
    return rows, top - S(gap)


def card_background(L, left, top, right, bottom, first_item):
    """The rounded card behind a block, plus its hover outline. Returns the box tag."""
    tag = L.box(left, top, right, bottom, S(14), T.CARD, T.BORDER, below=first_item)
    L.hover_target((left, top, right, bottom), S(14), ring_size="large")
    return tag


# --------------------------------------------------------------------------
# Blocks
# --------------------------------------------------------------------------

class DiagnosisBlock:
    """The 'Diagnosis' card at the top of the Health tab: an ordered to-do list,
    every step in its own panel."""

    def __init__(self, steps, more=0):
        self.steps, self.more = steps, more      # steps: [(title, why), ...]

    def draw(self, L, left, right, y):
        top = y + S(CARD_MARGIN)
        pad = S(CARD_PAD)
        heading = L.text(left + pad, top + S(22), t("dx_title"), 20, "bold")
        y_now = L.bottom(heading) + S(6)
        x0, x1 = left + pad, right - pad

        if not self.steps:
            ok = T.STATUS_STYLE["ok"]["color"]

            def all_good(x, cy, width):
                mark = L.text(x, cy, "✓", 18, "bold", ok, bg=T.SUBTLE)
                title = L.text(x + S(34), cy, t("dx_all_good"), 17, "bold", bg=T.SUBTLE, width=width - S(34))
                why = L.text(x + S(34), L.bottom(title) + S(6), t("dx_all_good_why"), 15, color=T.SECONDARY,
                             bg=T.SUBTLE, width=width - S(34))
                return mark, max(L.bottom(mark), L.bottom(why))

            _, y_now = panel(L, x0, y_now + S(12), x1, all_good, T.SUBTLE)
        else:
            intro = L.text(x0, y_now, t("dx_intro"), 15, color=T.SECONDARY, width=x1 - x0)
            y_now = L.bottom(intro) + S(16)
            badge = S(30)
            for number, (title_text, why_text) in enumerate(self.steps, start=1):

                def step(x, cy, width, number=number, title_text=title_text, why_text=why_text):
                    number_item = L.text(x + badge / 2, cy + badge / 2, str(number), 14, "bold", anchor="center")
                    circle = L.box(x, cy, x + badge, cy + badge, badge // 2, T.CARD, below=number_item)
                    text_x = x + badge + S(16)
                    title = L.text(text_x, cy + S(3), title_text, 16, "bold", bg=T.SUBTLE, width=x + width - text_x)
                    why = L.text(text_x, L.bottom(title) + S(5), why_text, 15, color=T.SECONDARY, bg=T.SUBTLE,
                                 width=x + width - text_x)
                    return circle, max(cy + badge, L.bottom(why))      # the circle is the lowest layer

                _, y_now = panel(L, x0, y_now, x1, step, T.SUBTLE)
                y_now += S(10)
            y_now -= S(10)
            if self.more:
                more = L.text(x0 + S(PANEL_PAD_X), y_now + S(14), tn("dx_more", self.more), 14, color=T.MUTED)
                y_now = L.bottom(more)

        bottom = y_now + S(24)
        card_background(L, left, top, right, bottom, heading)
        return bottom + S(CARD_MARGIN)


class HeadingBlock:
    def __init__(self, text, count=None):
        self.text = text.upper() + (f"   {count}" if count is not None else "")

    def draw(self, L, left, right, y):
        item = L.text(left + S(4), y + S(24), self.text, 13, "bold", T.MUTED, bg=T.BACKGROUND)
        return L.bottom(item) + S(8)


class SkeletonBlock:
    """A grey placeholder card shown while loading. Its bars 'breathe' (see CanvasList.pulse)."""

    def __init__(self, index):
        self.index = index

    def draw(self, L, left, right, y):
        top, bottom = y + S(CARD_MARGIN), y + S(CARD_MARGIN) + S(118)
        L.box(left, top, right, bottom, S(14), T.CARD, T.BORDER)
        width = right - left
        bars = ((top + S(38), S(180 + 40 * (self.index % 3)), S(16)),
                (top + S(74), int(width * (0.55 - 0.08 * (self.index % 2))), S(12)))
        for bar_y, bar_w, thickness in bars:
            item = L.canvas.create_line(left + S(34), bar_y, left + S(34) + bar_w, bar_y, width=thickness,
                                        capstyle="round", fill=resolve(T.SUBTLE))
            L.skeleton_items.append(item)
        return bottom + S(CARD_MARGIN)


class MessageBlock:
    def __init__(self, title, message):
        self.title, self.message = title, message

    def draw(self, L, left, right, y):
        top = y + S(CARD_MARGIN)
        pad = S(CARD_PAD)
        title = L.text(left + pad, top + S(22), self.title, 19, "bold")
        _, _, bottom = text_panel(L, left + pad, L.bottom(title) + S(12), right - pad, self.message, 15,
                                  T.SECONDARY, T.SUBTLE)
        bottom += S(22)
        card_background(L, left, top, right, bottom, title)
        return bottom + S(CARD_MARGIN)


class NoteBlock:
    """A quiet card holding one line of muted text."""

    def __init__(self, text):
        self.text = text

    def draw(self, L, left, right, y):
        top = y + S(CARD_MARGIN)
        pad = S(CARD_PAD)
        item = L.text(left + pad, top + S(20), self.text, 15, color=T.MUTED, width=right - left - 2 * pad)
        bottom = L.bottom(item) + S(20)
        L.box(left, top, right, bottom, S(14), T.CARD, T.BORDER, below=item)
        return bottom + S(CARD_MARGIN)


class CardBlock:
    """One health check result: dot, title, status, summary, 'How to fix' box, details link."""

    def __init__(self, result, on_action):
        self.result = result
        self.on_action = on_action        # on_action(target, button text)
        self.details_open = False
        self.details_rows = []
        self.details_height = 0
        self.card_box = None

    def toggle_details(self, L):
        if not self.details_open:
            self.details_open = True
            L.relayout()                                   # draw it open...
            L.slide_details(self, opening=True)            # ...then animate from closed to open
        else:
            def finished():
                self.details_open = False
                L.relayout()
            L.slide_details(self, opening=False, on_done=finished)

    def draw(self, L, left, right, y):
        r = self.result
        color = T.STATUS_STYLE[r.status]["color"]
        c = L.canvas
        top = y + S(CARD_MARGIN)
        pad = S(CARD_PAD)
        text_x = left + pad + S(28)
        text_right = right - pad

        # Title first: it's this card's first (lowest) item, so the card background goes under it.
        title = L.text(text_x, top + S(22), r.title, 19, "bold")
        title_box = c.bbox(title)
        middle = (title_box[1] + title_box[3]) / 2
        L.text(left + pad, middle, "●", 14, color=color, anchor="w")
        L.text(text_right, middle, t(f"status_{r.status}"), 14, "bold", color, anchor="e")
        _, _, y_now = text_panel(L, text_x, L.bottom(title) + S(10), text_right, r.summary, 16, T.SECONDARY, T.SUBTLE)

        # "How to fix" box: every step in its own panel, then buttons that open the right Windows tool
        if r.fix or r.actions:
            box_top = y_now + S(14)
            inner_x0, inner_x1 = text_x + S(16), text_right - S(16)
            iy = box_top + S(16)
            lowest_inside = None
            if r.fix:
                heading = L.text(inner_x0 + S(4), iy, t("how_to_fix"), 15, "bold", bg=T.SUBTLE)
                rows, iy = panel_rows(L, inner_x0, inner_x1, L.bottom(heading) + S(10), r.fix,
                                      lambda n: f"{n}.", 15, T.TEXT, T.CARD, gap=8)
                lowest_inside = heading
            if r.actions:
                iy += S(14) if r.fix else 0
                bx = inner_x0
                for label, target in r.actions:
                    caption = L.text(bx + S(16), iy + S(19), label + "  ↗", 14, bg=T.CARD, anchor="w")
                    bx1 = L.right_edge(caption) + S(16)
                    button = L.box(bx, iy, bx1, iy + S(38), S(9), T.CARD, T.BORDER_STRONG, below=caption)
                    lowest_inside = lowest_inside or button     # the button's background is its lowest item
                    L.hover_target((bx, iy, bx1, iy + S(38)), S(9), bg=T.SUBTLE,
                                   on_click=lambda t_=target, n=label: self.on_action(t_, n),
                                   on_enter=lambda b=button: L.recolor_box(b, T.BORDER),
                                   on_leave=lambda b=button: L.recolor_box(b, T.CARD))
                    bx = bx1 + S(12)
                iy += S(38)
            box_bottom = iy + S(16)
            # The heading was drawn first inside the box (or the first button, if there are no steps),
            # so putting the box right under it puts it under everything inside.
            L.box(text_x, box_top, text_right, box_bottom, S(11), T.SUBTLE, below=lowest_inside)
            y_now = box_bottom

        # "Show details" link - the technical text is only drawn while it's open
        self.details_rows = []
        self.details_height = 0
        if r.details:
            label = (t("hide_details") + "   ▴") if self.details_open else (t("show_details") + "   ▾")
            toggle = L.text(text_x, y_now + S(16), label, 15, color=T.MUTED)
            tb = c.bbox(toggle)
            L.hover_target((tb[0] - S(4), tb[1] - S(2), tb[2] + S(4), tb[3] + S(2)), ring=False,
                           on_click=lambda: self.toggle_details(L),
                           on_enter=lambda: c.itemconfigure(toggle, fill=resolve(T.TEXT)),
                           on_leave=lambda: c.itemconfigure(toggle, fill=resolve(T.MUTED)))
            y_now = L.bottom(toggle)
            if self.details_open:
                closed_end = y_now
                self.details_rows, y_now = panel_rows(L, text_x, text_right, y_now + S(10), r.details,
                                                      lambda n: "•", 15, T.TEXT, T.SUBTLE, gap=6)
                self.details_height = y_now - closed_end     # how much taller the card is when open

        bottom = y_now + S(22)
        self.card_box = card_background(L, left, top, right, bottom, title)
        return bottom + S(CARD_MARGIN)


class OverviewBlock:
    """'At a glance': the most important facts as clickable tiles, two per row."""

    def __init__(self, overview, on_copy):
        self.overview = overview
        self.on_copy = on_copy            # on_copy(text, message)

    def draw(self, L, left, right, y):
        top = y + S(CARD_MARGIN)
        pad = S(22)
        heading = L.text(left + S(CARD_PAD), top + S(22), t("at_a_glance"), 19, "bold")
        row_y = L.bottom(heading) + S(14)
        gap = S(12)
        tile_w = (right - left - 2 * pad - gap) / 2
        for start in range(0, len(self.overview), 2):
            drawn, row_bottom = [], row_y
            for col, (title, value, detail) in enumerate(self.overview[start:start + 2]):
                x0 = left + pad + col * (tile_w + gap)
                inner, width = x0 + S(18), tile_w - S(36)
                a = L.text(inner, row_y + S(16), title.upper(), 13, "bold", T.MUTED, bg=T.SUBTLE)
                b = L.text(inner, L.bottom(a) + S(6), value, 17, "bold", bg=T.SUBTLE, width=width)
                d = L.text(inner, L.bottom(b) + S(5), detail, 14, color=T.SECONDARY, bg=T.SUBTLE, width=width)
                drawn.append((x0, a, title, value, detail))
                row_bottom = max(row_bottom, L.bottom(d) + S(16))
            for x0, first, title, value, detail in drawn:
                tile = L.box(x0, row_y, x0 + tile_w, row_bottom, S(11), T.SUBTLE, below=first)
                copy_text = f"{value} ({detail})" if detail else value
                L.hover_target((x0, row_y, x0 + tile_w, row_bottom), S(11), bg=T.CARD,
                               on_click=lambda c_=copy_text, n=title: self.on_copy(c_, t("copied", what=n.lower())),
                               on_enter=lambda b_=tile: L.recolor_box(b_, T.BORDER),
                               on_leave=lambda b_=tile: L.recolor_box(b_, T.SUBTLE))
            row_y = row_bottom + gap
        bottom = row_y - gap + S(22)
        card_background(L, left, top, right, bottom, heading)
        return bottom + S(CARD_MARGIN)


class SpecBlock:
    """One section of the System tab: every label / value row in its own panel.
    Click a value to copy it."""

    LABEL_WIDTH = 220

    def __init__(self, title, rows, on_copy):
        self.title, self.rows, self.on_copy = title, rows, on_copy

    def draw(self, L, left, right, y):
        c = L.canvas
        top = y + S(CARD_MARGIN)
        pad = S(CARD_PAD)
        heading = L.text(left + pad, top + S(22), self.title, 19, "bold")
        row_y = L.bottom(heading) + S(12)
        x0, x1 = left + pad, right - pad
        for label, value in self.rows:
            if value is None:        # sub-heading, e.g. one RAM stick
                sub = L.text(x0 + S(4), row_y + S(10), label, 16, "bold")
                row_y = L.bottom(sub) + S(8)
                continue

            def content(x, cy, width, label=label, value=value):
                name = L.text(x, cy, label, 15, color=T.MUTED, bg=T.SUBTLE, width=S(self.LABEL_WIDTH) - S(16))
                value_x = x + S(self.LABEL_WIDTH)
                val = L.text(value_x, cy, str(value), 15, bg=T.SUBTLE, width=x + width - value_x)
                vb = c.bbox(val)
                L.hover_target((vb[0] - S(4), vb[1] - S(2), vb[2] + S(4), vb[3] + S(2)), ring=False,
                               on_click=lambda v=str(value), n=label: self.on_copy(v, t("copied", what=n)),
                               on_enter=lambda i=val: c.itemconfigure(i, fill=resolve(T.LINK_HOVER)),
                               on_leave=lambda i=val: c.itemconfigure(i, fill=resolve(T.TEXT)))
                return name, max(L.bottom(name), L.bottom(val))

            _, row_y = panel(L, x0, row_y, x1, content, T.SUBTLE)
            row_y += S(6)
        bottom = row_y - S(6) + S(22)
        card_background(L, left, top, right, bottom, heading)
        return bottom + S(CARD_MARGIN)


class LanguageBlock:
    """Settings: choose the app's language. The choice applies after a restart.
    Picking an option cross-fades the highlight from the old button to the new one."""

    def __init__(self, selected, needs_restart, on_select, on_restart):
        self.selected = selected              # language code chosen in the settings
        self.needs_restart = needs_restart
        self.on_select, self.on_restart = on_select, on_restart
        self.buttons = {}                     # code -> (box tag, caption item)
        self.note_items, self.note_panel, self.restart_box = [], None, None

    def pick(self, L, code):
        """Animate the highlight moving to the clicked language, then save the choice."""
        old_box, old_caption = self.buttons[self.selected]
        new_box, new_caption = self.buttons[code]
        L.animating = True
        L._set_hover(None)

        def step(p):
            L.recolor_box(new_box, blend(T.CARD, T.PRIMARY, p), blend(T.BORDER_STRONG, T.PRIMARY, p))
            L.canvas.itemconfigure(new_caption, fill=blend(T.TEXT, T.PRIMARY_TEXT, p))
            L.recolor_box(old_box, blend(T.PRIMARY, T.CARD, p), blend(T.PRIMARY, T.BORDER_STRONG, p))
            L.canvas.itemconfigure(old_caption, fill=blend(T.PRIMARY_TEXT, T.TEXT, p))

        def done():
            L.animating = False
            self.on_select(code)

        animate(L, 240, step, done)

    def reveal_note(self, L):
        """Fade in the 'restart to apply' note and button."""
        note, caption = self.note_items if self.note_items else (None, None)

        def step(p):
            # Everything starts as the card's colour (invisible) and fades to its real colour.
            if self.note_panel:
                L.recolor_box(self.note_panel, blend(T.CARD, T.SUBTLE, p))
            if note:
                L.canvas.itemconfigure(note, fill=blend(T.CARD, T.TEXT, p))
            if self.restart_box:
                L.recolor_box(self.restart_box, blend(T.CARD, T.PRIMARY, p))
            if caption:
                L.canvas.itemconfigure(caption, fill=blend(T.CARD, T.PRIMARY_TEXT, p))

        step(0)
        animate(L, 280, step)

    def draw(self, L, left, right, y):
        top = y + S(CARD_MARGIN)
        pad = S(CARD_PAD)
        heading = L.text(left + pad, top + S(22), t("language"), 19, "bold")
        desc = L.text(left + pad, L.bottom(heading) + S(8), t("language_desc"), 15, color=T.SECONDARY,
                      width=right - left - 2 * pad)
        by = L.bottom(desc) + S(18)
        bx = left + pad
        self.buttons = {}
        for code, name in LANGUAGES.items():
            chosen = code == self.selected
            fill, text_color = (T.PRIMARY, T.PRIMARY_TEXT) if chosen else (T.CARD, T.TEXT)
            caption = L.text(bx + S(22), by + S(21), ("✓  " if chosen else "") + name, 15, "bold",
                             text_color, bg=fill, anchor="w")
            bx1 = max(L.right_edge(caption) + S(22), bx + S(150))
            # Both buttons get a border (the chosen one's matches its fill), so colours can cross-fade.
            button = L.box(bx, by, bx1, by + S(42), S(10), fill, T.PRIMARY if chosen else T.BORDER_STRONG,
                           below=caption)
            self.buttons[code] = (button, caption)
            L.hover_target((bx, by, bx1, by + S(42)), S(10), bg=T.CARD,
                           on_click=None if chosen else (lambda c_=code: self.pick(L, c_)),
                           on_enter=None if chosen else (lambda b=button: L.recolor_box(b, T.SUBTLE)),
                           on_leave=None if chosen else (lambda b=button: L.recolor_box(b, T.CARD)))
            bx = bx1 + S(12)
        bottom = by + S(42)

        self.note_items, self.note_panel, self.restart_box = [], None, None
        if self.needs_restart:
            self.note_panel, note, ny = text_panel(L, left + pad, bottom + S(18), right - pad, t("restart_note"),
                                                   15, T.TEXT, T.SUBTLE)
            ry = ny + S(12)
            caption = L.text(left + pad + S(20), ry + S(19), t("restart_now") + "  ↻", 14, "bold",
                             T.PRIMARY_TEXT, bg=T.PRIMARY, anchor="w")
            rx1 = L.right_edge(caption) + S(20)
            self.restart_box = L.box(left + pad, ry, rx1, ry + S(38), S(9), T.PRIMARY, below=caption)
            L.hover_target((left + pad, ry, rx1, ry + S(38)), S(9), bg=T.CARD, on_click=self.on_restart)
            self.note_items = [note, caption]
            bottom = ry + S(38)

        bottom += S(24)
        card_background(L, left, top, right, bottom, heading)
        return bottom + S(CARD_MARGIN)
