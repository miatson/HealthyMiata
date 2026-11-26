"""
app.py - the window of HealthyMiata.

Run it with:  py app.py        (or build the .exe with build_exe.bat)

This file only draws things on screen:
  checks.py      does the health checks          (Health tab)
  specs.py       collects the PC's specs         (System tab)
  ui_effects.py  fast text, animations, smooth scrolling, tabs, pop-up messages

Speed tips used here:
  - All text uses FastLabel (plain tkinter) instead of CTkLabel - far cheaper to draw.
  - Only the cards you can see animate in; the rest just appear.
  - The animation timer only runs while something is actually moving.
  - Text re-wraps once after you finish resizing, not on every pixel.
"""

import ctypes
import json
import math
import os
import subprocess
import sys
import threading
import time
from datetime import datetime

import customtkinter as ctk

from checks import BAD, INFO, OK, WARN, CheckResult, run_all_checks
from specs import collect_specs
from transitions import PaintDrip, Splash, crossfade, screenshot
from ui_effects import (FastFrame, FastLabel, SmoothScrollFrame, TabSwitcher, Toast, animate, blend,
                        fade_in, resolve)

APP_NAME = "HealthyMiata"
APP_VERSION = "0.6"
FONT_FAMILY = "Segoe UI"

# Colours: (light mode = warm beige, dark mode = deep charcoal)
BACKGROUND    = ("#f3ede2", "#0b0c0e")
CARD          = ("#fbf8f2", "#131417")
BORDER        = ("#e7dece", "#212328")
BORDER_STRONG = ("#d5c8b2", "#2f3238")
SUBTLE        = ("#f0e9dc", "#1b1d21")   # "How to fix" box, tiles, skeletons
TEXT          = ("#2a251f", "#eceef1")
SECONDARY     = ("#5a5145", "#b1b7c0")   # summaries and details
MUTED         = ("#887d6c", "#8b929c")   # labels, hints
LINK_HOVER    = ("#a3561a", "#7aa7ff")
PRIMARY       = ("#3a332a", "#e5e7eb")
PRIMARY_HOVER = ("#51483c", "#c9cdd3")
PRIMARY_TEXT  = ("#fbf8f2", "#0b0c0e")

STATUS_STYLE = {
    BAD:  {"color": "#d04545", "label": "Issue"},
    WARN: {"color": "#c98a12", "label": "Warning"},
    OK:   {"color": "#2e9e62", "label": "OK"},
    INFO: {"color": "#7b8794", "label": "Info"},
}
STATUS_ORDER = {BAD: 0, WARN: 1, OK: 2, INFO: 3}
ANIMATED_CARDS = 7      # only the first few cards (the ones you can see) animate in

THEMES = ["System", "Light", "Dark"]
THEME_ICONS = {"System": "â—", "Light": "â€", "Dark": "âľ"}
SETTINGS_FILE = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME, "settings.json")


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def font(size=16, weight="normal"):
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def resource_path(relative):
    """Find a bundled file both when running as a script and inside the .exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative)


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(settings):
    try:
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    except OSError:
        pass   # not being able to save settings shouldn't crash the app


def open_target(target):
    """Open a Windows tool, settings page or website."""
    if isinstance(target, (list, tuple)):
        subprocess.Popen(list(target))
    else:
        os.startfile(target)


# --------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------

class HealthyMiataApp(ctk.CTk):
    def __init__(self):
        self.settings = load_settings()
        ctk.set_appearance_mode(self.settings.get("theme", "System"))
        super().__init__(fg_color=BACKGROUND)
        self.attributes("-alpha", 0.0)     # invisible until the splash screen covers it
        FastLabel.family = FONT_FAMILY
        try:
            FastLabel.set_scaling(ctk.ScalingTracker.get_widget_scaling(self))
        except Exception:
            FastLabel.set_scaling(1.0)

        self.title(APP_NAME)
        self.minsize(760, 620)
        self.restore_window_position()
        icon = resource_path(os.path.join("assets", "icon.ico"))
        if os.path.exists(icon):
            self.iconbitmap(icon)

        # State
        self.results = []
        self.specs = None
        self.last_scan = None
        self.scanning = False
        self.loading_specs = False
        self.scan_generation = 0       # bumps every scan, so old animations know to stop
        self.specs_generation = 0
        self.progress_value = 0.0
        self.progress_target = 0.0
        self.pulse_phase = 0.0
        self.frame_count = 0
        self.loop_running = False
        self.current_page = None
        self.wrapping_labels = []      # (label, how much narrower than full width, or "half")
        self.wrap_width = 720
        self.resize_job = None
        self.skeleton_bars = []
        self.splash = None
        self.page_overlay = None
        self.painting = False

        # Layout (the footer is packed before the pages so it stays at the bottom)
        self.build_header()
        self.build_footer()
        self.pages = ctk.CTkFrame(self, fg_color="transparent")
        self.pages.pack(fill="both", expand=True)
        self.health_page = self.build_health_page()
        self.system_page = self.build_system_page()
        self.toast = Toast(self, font(15, "bold"), bg=PRIMARY, fg=PRIMARY_TEXT)

        self.show_page("Health", animated=False)
        self.bind_shortcuts()
        self.bind("<Configure>", self.on_resize)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.after(1, self.start_splash)
        self.after(150, self.start_scan)
        self.after(400, self.load_specs)

    # CustomTkinter calls this whenever light/dark mode changes (also when
    # Windows itself switches while the theme is set to "System").
    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        FastLabel.refresh_theme()

    def _windows_set_titlebar_color(self, color_mode):
        """Replaces CustomTkinter's version, which hides and re-shows the whole window
        on every theme change (a visible flash). Windows 10/11 can recolour the title bar
        directly - we just ask it to redraw the window frame afterwards."""
        value = ctypes.c_int(1 if color_mode.lower() == "dark" else 0)
        try:
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            for attribute in (20, 19):    # DWMWA_USE_IMMERSIVE_DARK_MODE (new / older Windows 10)
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value),
                                                              ctypes.sizeof(value)) == 0:
                    break
            # SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0010 | 0x0020)
        except Exception:
            pass

    # ------------------------------------------------------------ splash screen

    def start_splash(self):
        """Cover the window with the splash screen while everything loads underneath."""
        try:
            self.update_idletasks()
            self.splash = Splash(self, APP_NAME, family=FONT_FAMILY, scaling=FastLabel.scaling, colors={
                "bg": resolve(BACKGROUND), "text": resolve(TEXT), "muted": resolve(MUTED),
                "track": resolve(BORDER), "accent": STATUS_STYLE[OK]["color"],
            })
            self.splash.run()
            self.after(15000, self.end_splash)      # safety net: never stay on the splash forever
        except Exception:
            self.splash = None
        finally:
            self.attributes("-alpha", 1.0)          # the app underneath may now become visible

    def end_splash(self):
        if self.splash and not self.splash.closed:
            self.splash.finish(on_done=lambda: setattr(self, "splash", None))

    # ------------------------------------------------------------ building blocks

    def text(self, parent, text, size=16, weight="normal", color=TEXT, bg=CARD, wrap=None, **kwargs):
        """Fast text. wrap=None: one line. A number: as wide as the window minus that. 'half': half width."""
        label = FastLabel(parent, text=text, size=size, weight=weight, color=color, bg=bg,
                          wrap=self.wrap_for(wrap) if wrap is not None else 0, **kwargs)
        if wrap is not None:
            self.wrapping_labels.append((label, wrap))
        return label

    # Buttons sit in plain (fast) frames, so we tell them their background colour
    # (bg_color) - that keeps their rounded corners correct after a theme switch.
    def primary_button(self, parent, text, command, width=130):
        return ctk.CTkButton(parent, text=text, command=command, width=width, height=40, corner_radius=9,
                             fg_color=PRIMARY, hover_color=PRIMARY_HOVER, text_color=PRIMARY_TEXT,
                             text_color_disabled=MUTED, font=font(15, "bold"), bg_color=BACKGROUND)

    def secondary_button(self, parent, text, command, width=130, height=40, size=15):
        return ctk.CTkButton(parent, text=text, command=command, width=width, height=height, corner_radius=9,
                             fg_color=BACKGROUND, hover_color=SUBTLE, border_width=1,
                             border_color=BORDER_STRONG, text_color=TEXT, text_color_disabled=MUTED,
                             font=font(size), bg_color=BACKGROUND)

    def card(self, parent):
        frame = ctk.CTkFrame(parent, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=14)
        frame.base_pady = (7, 7)
        frame.pack(fill="x", padx=12, pady=(31, 7))
        return frame

    def spacer(self, parent, row, height=20):
        """Empty space at the bottom of a card - just a minimum row height, no extra widget."""
        parent.grid_rowconfigure(row, minsize=round(height * FastLabel.scaling))

    # ------------------------------------------------------------ layout

    def build_header(self):
        header = FastFrame(self, bg=BACKGROUND)
        header.pack(fill="x", padx=36, pady=(26, 0))

        names = FastFrame(header, bg=BACKGROUND)
        names.pack(side="left")
        self.text(names, APP_NAME, size=32, weight="bold", bg=BACKGROUND).pack(anchor="w")
        self.text(names, "Your PC's health at a glance", size=16, color=MUTED, bg=BACKGROUND).pack(anchor="w")

        self.theme_button = self.secondary_button(header, "", self.cycle_theme, width=112, height=36, size=14)
        self.theme_button.pack(side="right", anchor="n", pady=(8, 0))
        self.update_theme_button()

        toolbar = FastFrame(self, bg=BACKGROUND)
        toolbar.pack(fill="x", padx=36, pady=(22, 16))
        self.tabs = TabSwitcher(toolbar, ["Health", "System"], self.show_page, size=18,
                                text_color=TEXT, muted_color=MUTED, indicator_color=PRIMARY, bg=BACKGROUND)
        self.tabs.pack(side="left", anchor="s")

        # Buttons on the right change with the tab.
        self.health_actions = FastFrame(toolbar, bg=BACKGROUND)
        self.copy_report_button = self.secondary_button(self.health_actions, "Copy report", self.copy_report)
        self.copy_report_button.pack(side="left", padx=(0, 10))
        self.scan_button = self.primary_button(self.health_actions, "Scan again", self.start_scan)
        self.scan_button.pack(side="left")

        self.system_actions = FastFrame(toolbar, bg=BACKGROUND)
        self.copy_specs_button = self.secondary_button(self.system_actions, "Copy specs", self.copy_specs)
        self.copy_specs_button.pack(side="left", padx=(0, 10))
        self.refresh_button = self.primary_button(self.system_actions, "Refresh", self.load_specs)
        self.refresh_button.pack(side="left")

    def build_footer(self):
        footer = FastFrame(self, bg=BACKGROUND)
        footer.pack(side="bottom", fill="x", padx=38, pady=(0, 12))
        shortcuts = "F5  scan / refresh      Ctrl+1 / Ctrl+2  switch tabs      Ctrl+Shift+C  copy"
        self.text(footer, shortcuts, size=13, color=MUTED, bg=BACKGROUND).pack(side="left")
        self.text(footer, f"v{APP_VERSION}", size=13, color=MUTED, bg=BACKGROUND).pack(side="right")

    def build_health_page(self):
        page = ctk.CTkFrame(self.pages, fg_color="transparent")

        self.summary = ctk.CTkFrame(page, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=14)
        self.summary.pack(fill="x", padx=36, pady=(0, 10))
        top_row = FastFrame(self.summary, bg=CARD)
        top_row.pack(fill="x", padx=24, pady=(18, 0))
        self.summary_dot = self.text(top_row, "â—Ź", size=20, color=STATUS_STYLE[INFO]["color"])
        self.summary_dot.pack(side="left", padx=(0, 12))
        self.summary_title = self.text(top_row, "Getting readyâ€¦", size=24, weight="bold")
        self.summary_title.pack(side="left")
        self.summary_text = self.text(self.summary, "", size=16, color=SECONDARY)
        self.summary_text.pack(fill="x", padx=(26, 26), pady=(2, 20))
        self.progress = ctk.CTkProgressBar(self.summary, height=4, corner_radius=2,
                                           progress_color=PRIMARY, fg_color=SUBTLE)
        self.progress.set(0)

        self.health_list = self.make_scroll_list(page)
        return page

    def build_system_page(self):
        page = ctk.CTkFrame(self.pages, fg_color="transparent")
        self.text(page, "Everything you need when fixing, upgrading or asking for help.  Click any value to copy it.",
                  size=15, color=MUTED, bg=BACKGROUND).pack(fill="x", padx=38, pady=(0, 4))
        self.system_list = self.make_scroll_list(page)
        return page

    def make_scroll_list(self, parent):
        scroll = SmoothScrollFrame(parent, fg_color="transparent", scrollbar_button_color=BORDER_STRONG,
                                   scrollbar_button_hover_color=MUTED)
        scroll.pack(fill="both", expand=True, padx=24, pady=(0, 8))
        return scroll

    # ------------------------------------------------------------ tabs

    def show_page(self, name, animated=True):
        if name == self.current_page or self.painting:
            return
        pages = {"Health": self.health_page, "System": self.system_page}
        actions = {"Health": self.health_actions, "System": self.system_actions}
        old = self.current_page
        self.current_page = name

        def switch():
            if old:
                pages[old].place_forget()
                actions[old].pack_forget()
            actions[name].pack(side="right")
            pages[name].place(relx=0, rely=0, relwidth=1, relheight=1)

        self.tabs.select(name, animated=animated)     # the underline slides to the clicked tab
        if animated and old and not self.splash:
            if self.page_overlay and not self.page_overlay.closed:
                self.page_overlay.close()             # clicked again mid-fade: finish the old one
            # A picture of the old page fades away while the new page appears underneath.
            self.page_overlay = crossfade(self, self.pages, resolve(BACKGROUND), switch)
        else:
            switch()

    # ------------------------------------------------------------ animations

    def start_animation_loop(self):
        if not self.loop_running:
            self.loop_running = True
            self.animation_loop()

    def animation_loop(self):
        """Drives the progress bar and the 'breathing' loading effects. Stops when idle."""
        busy = False
        if self.progress.winfo_ismapped() and abs(self.progress_target - self.progress_value) > 0.002:
            self.progress_value += (self.progress_target - self.progress_value) * 0.14
            self.progress.set(self.progress_value)
            busy = True
        if self.scanning or self.loading_specs:
            busy = True
            self.frame_count += 1
            if self.frame_count % 2 == 0:              # 30 times a second is plenty for a soft pulse
                self.pulse_phase += 0.16
                wave = (math.sin(self.pulse_phase) + 1) / 2
                if self.scanning:
                    self.summary_dot.configure(fg=blend(BORDER_STRONG, MUTED, wave))
                self.skeleton_bars = [bar for bar in self.skeleton_bars if bar.winfo_exists()]
                color = blend(SUBTLE, BORDER, wave)
                for bar in self.skeleton_bars:
                    bar.configure(fg_color=color)
        if busy:
            self.after(16, self.animation_loop)
        else:
            self.loop_running = False

    def show_progress_bar(self):
        """Grow the thin progress bar into view."""
        self.progress.pack(fill="x", padx=26, pady=(0, 0))
        animate(self.progress, 260, lambda t: self.progress.pack(pady=(0, round(22 * t))))

    def hide_progress_bar(self):
        """Shrink it away instead of making the card jump."""
        def step(t):
            if not self.scanning:            # a new scan may have started meanwhile
                self.progress.pack(pady=(0, round(22 * (1 - t))))

        def done():
            if not self.scanning:
                self.progress.pack_forget()

        animate(self.progress, 320, step, on_done=done)

    def show_skeletons(self, parent, count):
        """Grey placeholder cards shown while loading."""
        for i in range(count):
            card = ctk.CTkFrame(parent, fg_color=CARD, border_color=BORDER, border_width=1,
                                corner_radius=14, height=112)
            card.pack(fill="x", padx=12, pady=7)
            title = ctk.CTkFrame(card, fg_color=SUBTLE, height=18, width=180 + 40 * (i % 3), corner_radius=9)
            title.place(x=28, y=28)
            line = ctk.CTkFrame(card, fg_color=SUBTLE, height=13, corner_radius=7)
            line.place(x=28, y=64, relwidth=0.55 - 0.08 * (i % 2))
            self.skeleton_bars += [title, line]

    def reveal(self, builders, generation_name):
        """Build the cards one after another. The first few slide up and fade in;
        the rest (below the visible area) are simply added, which keeps things smooth."""
        generation = getattr(self, generation_name)
        for i, build in enumerate(builders):
            animated = i < ANIMATED_CARDS
            delay = i * 55 if animated else ANIMATED_CARDS * 55 + (i - ANIMATED_CARDS) * 25
            self.after(delay, self._reveal_one, build, generation_name, generation, animated)

    def _reveal_one(self, build, generation_name, generation, animated):
        if getattr(self, generation_name) != generation:   # a newer scan started; skip
            return
        widget = build()
        top, bottom = widget.base_pady
        if animated:
            fade_in(widget, 420)
            animate(widget, 340, lambda t: widget.pack(pady=(round(top + 24 * (1 - t)), bottom)))
        else:
            widget.pack(pady=(top, bottom))

    def clear(self, container):
        for child in container.winfo_children():
            child.destroy()
        self.wrapping_labels = [(l, n) for l, n in self.wrapping_labels if l.winfo_exists()]
        FastLabel.forget_destroyed()

    # ------------------------------------------------------------ health scan

    def start_scan(self):
        if self.scanning:
            return
        self.scanning = True
        self.scan_generation += 1
        self.scan_started = time.perf_counter()
        self.scan_button.configure(state="disabled", text="Scanningâ€¦")
        self.copy_report_button.configure(state="disabled")

        self.clear(self.health_list)
        self.health_list.scroll_to_top()
        self.show_skeletons(self.health_list, 4)
        self.summary_title.configure(text="Scanning your PCâ€¦")
        self.summary_text.configure(text="Reading system logs and hardware status")
        fade_in(self.summary, 300)
        self.progress_value, self.progress_target = 0.0, 0.04
        self.progress.set(0)
        self.show_progress_bar()
        self.start_animation_loop()

        threading.Thread(target=self.scan_in_background, daemon=True).start()

    def scan_in_background(self):
        # The window may only be changed from the main thread, so every
        # update is handed back to it with self.after(0, ...).
        def on_progress(done, total, text):
            self.after(0, self.show_progress, done / total, text)
        try:
            results = run_all_checks(on_progress)
        except Exception as error:
            results = [CheckResult("Scan", INFO, "The scan couldn't finish.", details=[str(error)])]
        self.after(0, self.show_results, results)

    def show_progress(self, fraction, text):
        self.progress_target = max(self.progress_target, fraction)
        self.summary_text.configure(text=text)
        self.start_animation_loop()
        if self.splash:
            self.splash.set_status(text, fraction)

    def show_results(self, results):
        self.results = results
        self.scanning = False
        self.last_scan = datetime.now()
        elapsed = time.perf_counter() - self.scan_started
        self.progress_target = 1.0
        self.start_animation_loop()
        self.after(350, self.hide_progress_bar)
        self.scan_button.configure(state="normal", text="Scan again")
        self.copy_report_button.configure(state="normal")

        issues = [r for r in results if r.status == BAD]
        warnings = [r for r in results if r.status == WARN]
        healthy = [r for r in results if r.status == OK]
        info = [r for r in results if r.status == INFO]

        if issues:
            title, status = f"{len(issues)} issue{'s' if len(issues) != 1 else ''} need attention", BAD
        elif warnings:
            title, status = f"{len(warnings)} thing{'s' if len(warnings) != 1 else ''} to keep an eye on", WARN
        else:
            title, status = "Everything looks good", OK
        self.summary_title.configure(text=title)
        self.summary_text.configure(
            text=f"{len(issues)} issues  Â·  {len(warnings)} warnings  Â·  {len(healthy)} OK"
                 f"        Scanned at {self.last_scan:%H:%M} in {elapsed:.0f} s")
        end_color = STATUS_STYLE[status]["color"]
        self.summary_dot.color = end_color            # final colour (fade_in uses it)
        fade_in(self.summary, 450)

        self.clear(self.health_list)
        builders = []
        for heading, items in (("Needs attention", issues + warnings), ("Looks good", healthy), ("Other", info)):
            if items:
                builders.append(lambda h=heading, n=len(items): self.section_heading(self.health_list, h, n))
                builders += [lambda r=r: self.result_card(r) for r in items]
        self.reveal(builders, "scan_generation")
        self.end_splash()          # the cards slide in while the splash fades away

    def section_heading(self, parent, text, count=None):
        label_text = text.upper() + (f"   {count}" if count is not None else "")
        label = self.text(parent, label_text, size=13, weight="bold", color=MUTED, bg=BACKGROUND)
        label.base_pady = (20, 4)
        label.pack(fill="x", padx=16, pady=(44, 4))
        return label

    def result_card(self, result):
        """One card per check: status dot, title, summary, how-to-fix box, details dropdown."""
        style = STATUS_STYLE[result.status]
        card = self.card(self.health_list)
        card.grid_columnconfigure(1, weight=1)

        # Row 0: coloured dot, title, status word
        self.text(card, "â—Ź", size=15, color=style["color"]).grid(row=0, column=0, padx=(24, 12), pady=(20, 0))
        self.text(card, result.title, size=19, weight="bold").grid(row=0, column=1, sticky="w", pady=(20, 0))
        self.text(card, style["label"], size=14, weight="bold", color=style["color"]
                  ).grid(row=0, column=2, padx=(10, 24), pady=(20, 0), sticky="e")

        # Row 1: the plain-language summary
        self.text(card, result.summary, size=16, color=SECONDARY, wrap=0
                  ).grid(row=1, column=1, columnspan=2, sticky="w", padx=(0, 24), pady=(4, 0))
        row = 2

        # "How to fix" box: numbered steps + buttons that open the right tool
        if result.fix or result.actions:
            box = ctk.CTkFrame(card, fg_color=SUBTLE, corner_radius=10)
            box.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(0, 24), pady=(16, 0))
            row += 1
            if result.fix:
                self.text(box, "How to fix", size=15, weight="bold", bg=SUBTLE).pack(anchor="w", padx=18, pady=(14, 6))
                steps = "\n".join(f"{number}.  {step}" for number, step in enumerate(result.fix, start=1))
                self.text(box, steps, size=15, bg=SUBTLE, wrap=40).pack(anchor="w", padx=18, pady=2)
            if result.actions:
                buttons = FastFrame(box, bg=SUBTLE)
                buttons.pack(anchor="w", padx=16, pady=(12, 0))
                for text, target in result.actions:
                    ctk.CTkButton(buttons, text=text + "  â†—", height=36, corner_radius=8, font=font(14),
                                  fg_color=CARD, hover_color=BORDER, text_color=TEXT, border_width=1,
                                  border_color=BORDER_STRONG, width=10, bg_color=SUBTLE,
                                  command=lambda t=target, n=text: self.run_action(t, n)
                                  ).pack(side="left", padx=(0, 8))
            FastFrame(box, bg=SUBTLE, height=16).pack()

        # "Show details" dropdown with the technical info. The text is only
        # created the first time it's opened, which keeps the list light.
        if result.details:
            toggle = self.text(card, "Show details   â–ľ", size=15, color=MUTED, cursor="hand2")
            toggle.grid(row=row, column=1, sticky="w", pady=(14, 0))
            toggle.details = None
            toggle.details_row = row + 1
            toggle.bind("<Button-1>", lambda e: self.toggle_details(card, toggle, result.details))
            toggle.bind("<Enter>", lambda e: toggle.configure(fg=resolve(TEXT)))
            toggle.bind("<Leave>", lambda e: toggle.configure(fg=resolve(MUTED)))
            row += 2

        self.spacer(card, row)
        return card

    def toggle_details(self, card, toggle, lines):
        if toggle.details is None:           # first time: create the details text
            text = "\n".join(f"â€˘   {line}" for line in lines)
            toggle.details = self.text(card, text, size=15, color=SECONDARY, wrap=20)
            toggle.details.grid(row=toggle.details_row, column=1, columnspan=2, sticky="w",
                                padx=(0, 24), pady=(6, 0))
            toggle.details.grid_remove()
        details = toggle.details
        if details.winfo_manager():          # currently shown -> hide it
            details.grid_remove()
            toggle.configure(text="Show details   â–ľ")
        else:                                # currently hidden -> show it, fading in
            details.grid()
            toggle.configure(text="Hide details   â–´")
            fade_in(details, 300)

    def run_action(self, target, name):
        try:
            open_target(target)
            self.toast.show(name.replace("Open ", "Opening ").replace("Find ", "Searching for "))
        except OSError:
            self.toast.show("Couldn't open that, sorry")

    # ------------------------------------------------------------ system specs

    def load_specs(self):
        if self.loading_specs:
            return
        self.loading_specs = True
        self.specs_generation += 1
        self.refresh_button.configure(state="disabled", text="Loadingâ€¦")
        self.copy_specs_button.configure(state="disabled")
        self.clear(self.system_list)
        self.system_list.scroll_to_top()
        self.show_skeletons(self.system_list, 4)
        self.start_animation_loop()

        def work():
            try:
                specs = collect_specs()
            except Exception as error:
                specs = error
            self.after(0, self.show_specs, specs)
        threading.Thread(target=work, daemon=True).start()

    def show_specs(self, specs):
        self.loading_specs = False
        self.refresh_button.configure(state="normal", text="Refresh")
        self.clear(self.system_list)

        if isinstance(specs, Exception):
            card = self.card(self.system_list)
            card.pack(pady=7)
            self.text(card, "Couldn't read your PC's specs", size=19, weight="bold").pack(anchor="w", padx=26, pady=(20, 2))
            self.text(card, str(specs), size=15, color=SECONDARY, wrap=60).pack(anchor="w", padx=26, pady=(0, 20))
            return

        self.specs = specs
        self.copy_specs_button.configure(state="normal")
        builders = [lambda: self.overview_card(specs["overview"])]
        builders += [lambda t=title, r=rows: self.spec_card(t, r) for title, rows in specs["sections"]]
        self.reveal(builders, "specs_generation")
        self.after(2500, self.warm_up_page, self.system_page, "System")

    def warm_up_page(self, page, name):
        """Lay out a hidden page once in the background, so the first switch to it is instant.
        It's placed just outside the visible area (so you never see it), then removed again."""
        if self.current_page == name:
            return
        page.place(relx=1.0, rely=0, relwidth=1, relheight=1)
        self.update_idletasks()
        if self.current_page != name:
            page.place_forget()

    def pointer_inside(self, widget):
        """Is the mouse currently over `widget` (or something inside it)?"""
        under = self.winfo_containing(*self.winfo_pointerxy())
        while under is not None:
            if under == widget:
                return True
            under = under.master
        return False

    def overview_card(self, overview):
        """The 'At a glance' card: the most important facts as tiles."""
        card = self.card(self.system_list)
        card.grid_columnconfigure((0, 1), weight=1, uniform="tiles")
        self.text(card, "At a glance", size=19, weight="bold").grid(row=0, column=0, columnspan=2, sticky="w",
                                                                   padx=26, pady=(20, 10))
        for i, (title, value, detail) in enumerate(overview):
            tile = ctk.CTkFrame(card, fg_color=SUBTLE, corner_radius=11)
            left = i % 2 == 0
            tile.grid(row=1 + i // 2, column=i % 2, sticky="nsew",
                      padx=(22 if left else 6, 6 if left else 22), pady=6)
            labels = [
                self.text(tile, title.upper(), size=12, weight="bold", color=MUTED, bg=SUBTLE),
                self.text(tile, value, size=17, weight="bold", bg=SUBTLE, wrap="half"),
                self.text(tile, detail, size=14, color=SECONDARY, bg=SUBTLE, wrap="half"),
            ]
            labels[0].pack(anchor="w", padx=18, pady=(14, 2))
            labels[1].pack(anchor="w", padx=18)
            labels[2].pack(anchor="w", padx=18, pady=(2, 14))
            self.make_tile_interactive(tile, labels, f"{value} ({detail})" if detail else value, title.lower())
        self.spacer(card, 10, 16)
        return card

    def make_tile_interactive(self, tile, labels, copy_text, what):
        """The whole tile copies its value when clicked and lights up on hover."""
        def enter(event):
            tile.configure(fg_color=BORDER)
            for label in labels:
                label.configure(bg=resolve(BORDER))

        def leave(event):
            if self.pointer_inside(tile):     # moved onto a label inside the tile - still hovering
                return
            tile.configure(fg_color=SUBTLE)
            for label in labels:
                label.configure(bg=resolve(label.bg_color))

        for widget in [tile] + labels:
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda e: self.copy_text(copy_text, f"Copied {what}"), add="+")
            widget.bind("<Enter>", enter, add="+")
            widget.bind("<Leave>", leave, add="+")

    def spec_card(self, title, rows):
        card = self.card(self.system_list)
        card.grid_columnconfigure(0, minsize=round(210 * FastLabel.scaling))
        card.grid_columnconfigure(1, weight=1)

        self.text(card, title, size=19, weight="bold").grid(row=0, column=0, columnspan=2, sticky="w",
                                                           padx=26, pady=(20, 8))
        for row, (label, value) in enumerate(rows, start=1):
            if value is None:   # sub-heading, e.g. one RAM stick
                self.text(card, label, size=16, weight="bold").grid(row=row, column=0, columnspan=2, sticky="w",
                                                                    padx=26, pady=(14, 3))
                continue
            self.text(card, label, size=15, color=MUTED).grid(row=row, column=0, sticky="nw", padx=(26, 12), pady=4)
            value_label = self.text(card, str(value), size=15, wrap=175, cursor="hand2")
            value_label.grid(row=row, column=1, sticky="w", padx=(0, 26), pady=4)
            value_label.bind("<Button-1>", lambda e, l=label, v=value: self.copy_text(str(v), f"Copied {l}"))
            value_label.bind("<Enter>", lambda e, w=value_label: w.configure(fg=resolve(LINK_HOVER)))
            value_label.bind("<Leave>", lambda e, w=value_label: w.configure(fg=resolve(w.color)))
        self.spacer(card, len(rows) + 1, 18)
        return card

    # ------------------------------------------------------------ copying

    def copy_text(self, text, message):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()          # makes sure Windows receives the clipboard contents
        self.toast.show(message)

    def build_report(self):
        lines = [f"{APP_NAME} report  â€”  {self.last_scan:%Y-%m-%d %H:%M}", ""]
        if self.specs:
            lines += [f"{label}: {value}" for label, value in self.specs["summary"]] + [""]
        for r in sorted(self.results, key=lambda r: STATUS_ORDER[r.status]):
            lines.append(f"[{STATUS_STYLE[r.status]['label'].upper()}] {r.title}: {r.summary}")
            lines += [f"    - {d}" for d in r.details]
        return "\n".join(lines)

    def copy_report(self):
        if self.results:
            self.copy_text(self.build_report(), "Report copied. Paste it anywhere to ask for help")

    def copy_specs(self):
        if not self.specs:
            return
        lines = [f"{APP_NAME} â€” PC specs", "", "== At a glance =="]
        lines += [f"    {title}: {value}" + (f"  ({detail})" if detail else "")
                  for title, value, detail in self.specs["overview"]]
        lines.append("")
        for title, rows in self.specs["sections"]:
            lines.append(f"== {title} ==")
            lines += [f"  {label}" if value is None else f"    {label}: {value}" for label, value in rows]
            lines.append("")
        self.copy_text("\n".join(lines), "Specs copied to clipboard")

    # ------------------------------------------------------------ text wrapping

    def wrap_for(self, narrower_by):
        if narrower_by == "half":            # text inside a half-width tile
            return max(140, self.wrap_width // 2 - 45)
        return max(200, self.wrap_width - narrower_by)

    def on_resize(self, event):
        """Re-wrap text once the window has stopped changing size (not on every pixel)."""
        if event.widget is not self:
            return
        if self.resize_job:
            self.after_cancel(self.resize_job)
        self.resize_job = self.after(90, self.apply_wrap, event.width)

    def apply_wrap(self, window_width):
        self.resize_job = None
        new_width = max(340, int(window_width / FastLabel.scaling) - 172)   # = width of the text area in a card
        if abs(new_width - self.wrap_width) < 12:
            return
        self.wrap_width = new_width
        self.wrapping_labels = [(l, n) for l, n in self.wrapping_labels if l.winfo_exists()]
        for label, narrower_by in self.wrapping_labels:
            label.set_wrap(self.wrap_for(narrower_by))

    # ------------------------------------------------------------ theme, shortcuts, settings

    def update_theme_button(self):
        theme = self.settings.get("theme", "System")
        self.theme_button.configure(text=f"{THEME_ICONS[theme]}  {theme}")

    def cycle_theme(self):
        if self.painting or self.splash:
            return
        current = self.settings.get("theme", "System")
        theme = THEMES[(THEMES.index(current) + 1) % len(THEMES)]
        self.settings["theme"] = theme
        old_mode, old_bg = ctk.get_appearance_mode(), resolve(BACKGROUND)

        try:
            drip = PaintDrip(self, screenshot(self), old_bg)    # a picture of the app in the old theme
            drip.show()
        except Exception:
            drip = None

        # Switch the real app underneath, hidden behind the picture.
        ctk.set_appearance_mode(theme)
        self.update_theme_button()
        self.update_idletasks()

        if drip is None:
            return
        if ctk.get_appearance_mode() == old_mode:   # e.g. Dark â†’ System when Windows is dark: no change
            drip.fade_out(200)
            return

        # Pour the new colour over the old picture, then fade into the real (new-themed) app.
        self.painting = True
        new_bg = resolve(BACKGROUND)
        sheen = blend(new_bg, "#ffffff", 0.35 if ctk.get_appearance_mode() == "Light" else 0.10)

        def covered():
            drip.fade_out(420, on_done=lambda: setattr(self, "painting", False))

        drip.run(new_bg, sheen, covered)

    def bind_shortcuts(self):
        self.bind("<F5>", lambda e: self.refresh_current())
        self.bind("<Control-r>", lambda e: self.refresh_current())
        self.bind("<Control-Key-1>", lambda e: self.show_page("Health"))
        self.bind("<Control-Key-2>", lambda e: self.show_page("System"))
        self.bind("<Control-C>", lambda e: self.copy_report() if self.current_page == "Health" else self.copy_specs())

    def refresh_current(self):
        self.start_scan() if self.current_page == "Health" else self.load_specs()

    def restore_window_position(self):
        geometry = self.settings.get("geometry", "")
        try:
            size, x, y = geometry.replace("+", " ").split()[:3] if "+" in geometry else (geometry, None, None)
            if x is not None and not (-50 < int(x) < self.winfo_screenwidth() - 100
                                      and -50 < int(y) < self.winfo_screenheight() - 100):
                geometry = size          # saved position is off-screen (monitor unplugged?)
            self.geometry(geometry or "980x900")
        except (ValueError, TypeError):
            self.geometry("980x900")
        if self.settings.get("maximized"):
            self.after(50, lambda: self.state("zoomed"))

    def on_close(self):
        self.settings["maximized"] = self.state() == "zoomed"
        if not self.settings["maximized"]:
            self.settings["geometry"] = self.geometry()
        save_settings(self.settings)
        self.destroy()


def use_precise_timers(enable=True):
    """Windows timers normally tick only every ~15.6 ms, so an animation asking for a
    frame every 16 ms often gets one after 31 ms instead - that's visible stutter.
    timeBeginPeriod(1) asks for 1 ms precision while the app is open (games do the same)."""
    try:
        if enable:
            ctypes.windll.winmm.timeBeginPeriod(1)
        else:
            ctypes.windll.winmm.timeEndPeriod(1)
    except Exception:
        pass


if __name__ == "__main__":
    # Give the app its own taskbar identity, so Windows shows our icon instead of Python's.
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{APP_NAME}.App")
    except Exception:
        pass
    use_precise_timers(True)
    try:
        HealthyMiataApp().mainloop()
    finally:
        use_precise_timers(False)
