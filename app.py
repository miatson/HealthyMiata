"""
app.py - the window of HealthyMiata.

Run it with:  py app.py        (or build the .exe with build_exe.bat)

This file only puts things on screen:
  checks.py       does the health checks          (Health tab)
  specs.py        collects the PC's specs         (System tab)
  canvas_list.py  the scrolling lists, drawn on one canvas each (no ghosting)
  transitions.py  splash screen (with the first-launch language choice) and cross-fades
  ui_effects.py   fast labels, small animations, tabs, pop-up messages
  theme.py        colours and font
  i18n.py         all texts in English and Polish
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

import i18n
from canvas_list import (CanvasList, CardBlock, DiagnosisBlock, HeadingBlock, LanguageBlock, MessageBlock,
                         NoteBlock, OverviewBlock, SkeletonBlock, SpecBlock)
from checks import BAD, INFO, OK, WARN, CheckResult, run_all_checks
from diagnosis import build_diagnosis, split_steps
from rating import RatingGauge, health_score, rating_word
from i18n import LANGUAGES, t, tn
from specs import collect_specs
from theme import (BACKGROUND, BORDER, BORDER_STRONG, CARD, FONT_FAMILY, MUTED, PRIMARY, PRIMARY_HOVER,
                   PRIMARY_TEXT, SECONDARY, STATUS_ORDER, STATUS_STYLE, SUBTLE, TEXT)
from transitions import Splash, crossfade
from ui_effects import FastFrame, FastLabel, TabSwitcher, Toast, animate, blend, fade_in, resolve

APP_NAME = "HealthyMiata"
APP_VERSION = "0.9"
GITHUB_URL = "https://github.com/miatson"

PAGES = ["Health", "System", "Settings"]
THEMES = ["System", "Light", "Dark"]
THEME_ICONS = {"System": "◐", "Light": "☀", "Dark": "☾"}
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
        if self.settings.get("language") in LANGUAGES:
            i18n.set_language(self.settings["language"])
        super().__init__(fg_color=BACKGROUND)
        self.attributes("-alpha", 0.0)     # invisible until the splash screen covers it
        FastLabel.family = FONT_FAMILY
        try:
            FastLabel.set_scaling(ctk.ScalingTracker.get_widget_scaling(self))
        except Exception:
            FastLabel.set_scaling(1.0)

        self.title(APP_NAME)
        self.minsize(860, 640)
        self.restore_window_position()
        icon = resource_path(os.path.join("assets", "icon.ico"))
        if os.path.exists(icon):
            self.iconbitmap(icon)

        # State
        self.ui_built = False
        self.results = []
        self.specs = None
        self.last_scan = None
        self.scanning = False
        self.loading_specs = False
        self.results_shown = False      # first scan finished and drawn
        self.specs_shown = False        # specs finished (or failed) and drawn
        self.progress_value = 0.0
        self.progress_target = 0.0
        self.pulse_phase = 0.0
        self.loop_running = False
        self.current_page = None
        self.splash = None
        self.overlay = None             # the cross-fade currently running, if any
        self.score = None               # the latest HealthyMiata rating (0-100)
        self.pending_score = None       # shown once the splash has faded (first launch)

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(1, self.start_splash)

    # CustomTkinter calls this whenever light/dark mode changes (also when
    # Windows itself switches while the theme is set to "System").
    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        FastLabel.refresh_theme()
        for canvas_list in CanvasList.instances:
            canvas_list.relayout()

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

    def make_window_opaque(self):
        """Setting the window's transparency (for the start-up) makes Windows treat it as a
        'layered' window from then on, which is drawn more slowly. Switch that off again."""
        try:
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)            # GWL_EXSTYLE
            if style & 0x00080000:                                            # WS_EX_LAYERED
                ctypes.windll.user32.SetWindowLongW(hwnd, -20, style & ~0x00080000)
                ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0010 | 0x0020)
        except Exception:
            pass

    # ------------------------------------------------------------ start-up: splash, language, then the app

    def start_splash(self):
        """Cover the window with the splash screen. On the very first launch it asks for the
        language first; the app itself is only built once the language is known."""
        first_launch = self.settings.get("language") not in LANGUAGES
        try:
            self.update_idletasks()
            self.splash = Splash(self, APP_NAME, family=FONT_FAMILY, scaling=FastLabel.scaling,
                                 status="" if first_launch else t("starting"), colors={
                "bg": resolve(BACKGROUND), "text": resolve(TEXT), "muted": resolve(MUTED),
                "track": resolve(BORDER), "accent": STATUS_STYLE[OK]["color"],
                "button": resolve(CARD), "button_hover": resolve(SUBTLE),
            })
            self.splash.run()
        except Exception:
            self.splash = None
        finally:
            self.attributes("-alpha", 1.0)          # the app underneath may now become visible
            self.make_window_opaque()

        if first_launch and self.splash:
            self.splash.ask_language(LANGUAGES, "Choose your language  ·  Wybierz język", self.on_language_chosen)
        else:
            if first_launch:                        # no splash possible: fall back to English
                self.on_language_chosen("en")
                return
            self.begin()

    def on_language_chosen(self, code):
        self.settings["language"] = code
        save_settings(self.settings)
        i18n.set_language(code)
        if self.splash:
            self.splash.set_status(t("starting"))
        self.begin()

    def begin(self):
        """Build the window (in the chosen language) and start loading - all under the splash."""
        self.build_ui()
        self.after(100, self.start_scan)
        self.after(200, self.load_specs)
        self.after(20000, self.end_splash)          # safety net: never stay on the splash forever

    def build_ui(self):
        self.build_header()
        self.build_footer()
        self.pages = FastFrame(self, bg=BACKGROUND)
        self.pages.pack(fill="both", expand=True)
        self.page_frames = {"Health": self.build_health_page(), "System": self.build_system_page(),
                            "Settings": self.build_settings_page()}
        self.lists = {"Health": self.health_list, "System": self.system_list, "Settings": self.settings_list}
        self.toast = Toast(self, bg=PRIMARY, fg=PRIMARY_TEXT, family=FONT_FAMILY)
        self.show_page("Health", animated=False)
        self.bind_shortcuts()
        self.ui_built = True

    def maybe_end_splash(self):
        """Called whenever something finishes loading. The splash only goes away once the
        tabs are fully built, so you never see anything half-loaded."""
        if self.results_shown and self.specs_shown:
            self.prepare_hidden_pages()
            self.update()                           # let Windows paint everything (still under the splash)
            self.end_splash()

    def end_splash(self):
        if self.splash and not self.splash.closed:
            self.splash.finish(on_done=self.splash_gone, ready_text=t("ready"))

    def splash_gone(self):
        self.splash = None
        if self.pending_score is not None:          # let the rating count up now that it can be seen
            self.rating.set_score(self.pending_score)
            self.pending_score = None

    def prepare_hidden_pages(self):
        """Lay out the tabs that aren't showing, so switching to them later is instant.
        They're placed just outside the visible area for a moment (you never see them)."""
        for name in PAGES:
            if name != self.current_page:
                self.page_frames[name].place(relx=1.0, rely=0, relwidth=1, relheight=1)
                self.update_idletasks()
                self.lists[name].relayout()
                self.page_frames[name].place_forget()

    # ------------------------------------------------------------ building blocks

    def text(self, parent, text, size=16, weight="normal", color=TEXT, bg=CARD, **kwargs):
        return FastLabel(parent, text=text, size=size, weight=weight, color=color, bg=bg, **kwargs)

    # Buttons sit in plain (fast) frames, so we tell them their background colour
    # (bg_color) - that keeps their rounded corners correct after a theme switch.
    def primary_button(self, parent, text, command, width=140):
        return ctk.CTkButton(parent, text=text, command=command, width=width, height=40, corner_radius=9,
                             fg_color=PRIMARY, hover_color=PRIMARY_HOVER, text_color=PRIMARY_TEXT,
                             text_color_disabled=MUTED, font=font(15, "bold"), bg_color=BACKGROUND)

    def secondary_button(self, parent, text, command, width=140, height=40, size=15):
        return ctk.CTkButton(parent, text=text, command=command, width=width, height=height, corner_radius=9,
                             fg_color=BACKGROUND, hover_color=SUBTLE, border_width=1,
                             border_color=BORDER_STRONG, text_color=TEXT, text_color_disabled=MUTED,
                             font=font(size), bg_color=BACKGROUND)

    # ------------------------------------------------------------ layout

    def build_header(self):
        header = FastFrame(self, bg=BACKGROUND)
        header.pack(fill="x", padx=36, pady=(26, 0))

        names = FastFrame(header, bg=BACKGROUND)
        names.pack(side="left")
        self.text(names, APP_NAME, size=32, weight="bold", bg=BACKGROUND).pack(anchor="w")
        self.text(names, t("subtitle"), size=16, color=MUTED, bg=BACKGROUND).pack(anchor="w", pady=(2, 0))

        self.theme_button = self.secondary_button(header, "", self.cycle_theme, width=128, height=36, size=14)
        self.theme_button.pack(side="right", anchor="n", pady=(8, 0))
        self.update_theme_button()

        toolbar = FastFrame(self, bg=BACKGROUND)
        toolbar.pack(fill="x", padx=36, pady=(22, 16))
        tabs = [(name, t("tab_" + name.lower())) for name in PAGES]
        self.tabs = TabSwitcher(toolbar, tabs, self.show_page, size=18, text_color=TEXT, muted_color=MUTED,
                                indicator_color=PRIMARY, bg=BACKGROUND)
        self.tabs.pack(side="left", anchor="s")

        # Buttons on the right change with the tab.
        self.health_actions = FastFrame(toolbar, bg=BACKGROUND)
        self.copy_report_button = self.secondary_button(self.health_actions, t("copy_report"), self.copy_report,
                                                        width=150)
        self.copy_report_button.pack(side="left", padx=(0, 10))
        self.scan_button = self.primary_button(self.health_actions, t("scan_again"), self.start_scan, width=160)
        self.scan_button.pack(side="left")

        self.system_actions = FastFrame(toolbar, bg=BACKGROUND)
        self.copy_specs_button = self.secondary_button(self.system_actions, t("copy_specs"), self.copy_specs,
                                                       width=170)
        self.copy_specs_button.pack(side="left", padx=(0, 10))
        self.refresh_button = self.primary_button(self.system_actions, t("refresh"), self.load_specs)
        self.refresh_button.pack(side="left")

        self.settings_actions = FastFrame(toolbar, bg=BACKGROUND)    # no buttons on the Settings tab (yet)
        # An invisible spacer as tall as the buttons, so the tabs don't jump when switching to Settings.
        FastFrame(self.settings_actions, bg=BACKGROUND, height=40, width=1).pack()
        self.page_actions = {"Health": self.health_actions, "System": self.system_actions,
                             "Settings": self.settings_actions}

    def build_footer(self):
        footer = FastFrame(self, bg=BACKGROUND)
        footer.pack(side="bottom", fill="x", padx=38, pady=(0, 12))
        self.text(footer, t("footer"), size=13, color=MUTED, bg=BACKGROUND).pack(side="left")
        self.text(footer, f"v{APP_VERSION}", size=13, color=MUTED, bg=BACKGROUND).pack(side="right")
        # A small, quiet link to the author's GitHub - brightens on hover, opens in the browser.
        link = self.text(footer, t("github_tooltip"), size=13, color=MUTED, bg=BACKGROUND, cursor="hand2")
        link.pack(side="right", padx=(0, 16))
        link.bind("<Enter>", lambda e: link.configure(fg=resolve(TEXT)))
        link.bind("<Leave>", lambda e: link.configure(fg=resolve(MUTED)))
        link.bind("<Button-1>", lambda e: self.run_action(GITHUB_URL, "GitHub"))

    def build_health_page(self):
        page = FastFrame(self.pages, bg=BACKGROUND)

        self.summary = ctk.CTkFrame(page, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=14,
                                    bg_color=BACKGROUND)
        self.summary.pack(fill="x", padx=36, pady=(0, 12))
        top_row = FastFrame(self.summary, bg=CARD)
        top_row.pack(fill="x", padx=24, pady=(20, 0))
        self.summary_dot = self.text(top_row, "●", size=20, color=STATUS_STYLE[INFO]["color"])
        self.summary_dot.pack(side="left", padx=(0, 12))
        self.summary_title = self.text(top_row, t("getting_ready"), size=24, weight="bold")
        self.summary_title.pack(side="left")
        # The counts line sits in its own soft panel (as wide as its text, so it never reaches the rating ring).
        summary_panel = ctk.CTkFrame(self.summary, fg_color=SUBTLE, corner_radius=8, bg_color=CARD)
        summary_panel.pack(anchor="w", padx=24, pady=(10, 22))
        self.summary_text = self.text(summary_panel, t("scanning_text"), size=16, color=SECONDARY, bg=SUBTLE)
        self.summary_text.pack(padx=14, pady=7)
        self.progress = ctk.CTkProgressBar(self.summary, height=4, corner_radius=2,
                                           progress_color=PRIMARY, fg_color=SUBTLE)
        self.progress.set(0)
        # The HealthyMiata rating ring, on the right side of the summary card.
        self.rating = RatingGauge(self.summary, FONT_FAMILY)
        self.rating.place(relx=1.0, rely=0.5, x=-round(24 * FastLabel.scaling), anchor="e")

        self.health_list = CanvasList(page)
        self.health_list.pack(fill="both", expand=True, padx=22, pady=(0, 8))
        return page

    def build_system_page(self):
        page = FastFrame(self.pages, bg=BACKGROUND)
        self.text(page, t("system_intro"), size=15, color=MUTED, bg=BACKGROUND).pack(fill="x", padx=38, pady=(0, 6))
        self.system_list = CanvasList(page)
        self.system_list.pack(fill="both", expand=True, padx=22, pady=(0, 8))
        return page

    def build_settings_page(self):
        page = FastFrame(self.pages, bg=BACKGROUND)
        self.text(page, t("settings_intro"), size=15, color=MUTED, bg=BACKGROUND).pack(fill="x", padx=38, pady=(0, 6))
        self.settings_list = CanvasList(page)
        self.settings_list.pack(fill="both", expand=True, padx=22, pady=(0, 8))
        self.show_settings()
        return page

    def show_settings(self, reveal_note=False):
        chosen = self.settings.get("language", i18n.LANG)
        language = LanguageBlock(chosen, needs_restart=chosen != i18n.LANG, on_select=self.choose_language,
                                 on_restart=self.restart_app)
        self.settings_list.set_blocks([language, NoteBlock(t("more_settings"))])
        if reveal_note:
            language.reveal_note(self.settings_list)

    # ------------------------------------------------------------ settings actions

    def choose_language(self, code):
        """Remember the new language. The whole app is translated at start-up, so it's
        used after a restart (the Settings card offers a 'Restart now' button)."""
        self.settings["language"] = code
        save_settings(self.settings)
        self.show_settings(reveal_note=True)

    def restart_app(self):
        if getattr(sys, "frozen", False):           # running as HealthyMiata.exe
            command = [sys.executable]
        else:                                       # running as a Python script
            command = [sys.executable, os.path.abspath(__file__)]
        self.on_close()
        subprocess.Popen(command)

    # ------------------------------------------------------------ tabs

    def show_page(self, name, animated=True):
        if name == self.current_page or not hasattr(self, "page_frames"):
            return
        old = self.current_page
        self.current_page = name

        def switch():
            if old:
                self.page_frames[old].place_forget()
                self.page_actions[old].pack_forget()
            self.page_actions[name].pack(side="right")
            self.page_frames[name].place(relx=0, rely=0, relwidth=1, relheight=1)
            self.update_idletasks()
            if self.lists[name].canvas.winfo_width() != self.lists[name].width:   # window was resized meanwhile
                self.lists[name].relayout()

        self.tabs.select(name, animated=animated)     # the underline slides to the clicked tab
        if animated and old and not self.splash:
            self.run_crossfade(self.pages, switch, 300)
        else:
            switch()

    def run_crossfade(self, area, change, duration_ms):
        if self.overlay and not self.overlay.closed:
            self.overlay.close()                      # a previous fade is still running: finish it now
        self.overlay = crossfade(self, area, resolve(BACKGROUND), change, duration_ms)

    # ------------------------------------------------------------ animations

    def start_animation_loop(self):
        if not self.loop_running:
            self.loop_running = True
            self.animation_loop()

    def animation_loop(self):
        """Drives the progress bar and the 'breathing' loading placeholders. Stops when idle."""
        busy = False
        if self.progress.winfo_ismapped() and abs(self.progress_target - self.progress_value) > 0.002:
            self.progress_value += (self.progress_target - self.progress_value) * 0.14
            self.progress.set(self.progress_value)
            busy = True
        if self.scanning or self.loading_specs:
            busy = True
            self.pulse_phase += 0.08
            wave = (math.sin(self.pulse_phase) + 1) / 2
            if self.scanning:
                self.summary_dot.configure(fg=blend(BORDER_STRONG, MUTED, wave))
                self.health_list.pulse(wave)
            if self.loading_specs:
                self.system_list.pulse(wave)
        if busy:
            self.after(16, self.animation_loop)
        else:
            self.loop_running = False

    def show_progress_bar(self):
        """Grow the thin progress bar into view."""
        self.progress.pack(fill="x", padx=26, pady=(0, 0))
        animate(self.progress, 260, lambda p: self.progress.pack(pady=(0, round(22 * p))))

    def hide_progress_bar(self):
        """Shrink it away instead of making the card jump."""
        def step(p):
            if not self.scanning:            # a new scan may have started meanwhile
                self.progress.pack(pady=(0, round(22 * (1 - p))))

        def done():
            if not self.scanning:
                self.progress.pack_forget()

        animate(self.progress, 320, step, on_done=done)

    # ------------------------------------------------------------ health scan

    def start_scan(self):
        if self.scanning:
            return
        self.scanning = True
        self.scan_started = time.perf_counter()
        self.scan_button.configure(state="disabled", text=t("scanning_button"))
        self.copy_report_button.configure(state="disabled")

        self.health_list.set_blocks([SkeletonBlock(i) for i in range(4)])
        self.rating.clear()
        self.summary_title.configure(text=t("scanning_title"))
        self.summary_text.configure(text=t("scanning_text"))
        if not self.splash:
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
            results = [CheckResult(APP_NAME, INFO, t("check_failed"), details=[str(error)])]
        self.after(0, self.show_results, results)

    def show_progress(self, fraction, text):
        self.progress_target = max(self.progress_target, fraction)
        self.summary_text.configure(text=text)
        self.start_animation_loop()
        if self.splash:
            self.splash.set_status(text, fraction * 0.8)      # the last 20% is for building the tabs

    def show_results(self, results):
        self.results = results
        self.scanning = False
        self.last_scan = datetime.now()
        elapsed = time.perf_counter() - self.scan_started
        self.progress_target = 1.0
        self.start_animation_loop()
        self.after(350, self.hide_progress_bar)
        self.scan_button.configure(state="normal", text=t("scan_again"))
        self.copy_report_button.configure(state="normal")

        issues = [r for r in results if r.status == BAD]
        warnings = [r for r in results if r.status == WARN]
        healthy = [r for r in results if r.status == OK]
        info = [r for r in results if r.status == INFO]

        if issues:
            title, status = tn("issues_title", len(issues)), BAD
        elif warnings:
            title, status = tn("warnings_title", len(warnings)), WARN
        else:
            title, status = t("all_good"), OK
        self.summary_title.configure(text=title)
        self.summary_text.configure(text=t("counts", issues=len(issues), warnings=len(warnings), ok=len(healthy),
                                           time=f"{self.last_scan:%H:%M}", seconds=f"{elapsed:.0f}"))
        self.summary_dot.color = STATUS_STYLE[status]["color"]
        self.summary_dot.configure(fg=self.summary_dot.color)
        self.score = health_score(results)
        if self.splash:
            self.pending_score = self.score             # counts up once the splash has faded
        else:
            self.rating.set_score(self.score)

        steps, more = split_steps(build_diagnosis(results))
        blocks = [DiagnosisBlock(steps, more)]           # "what to do, in order" comes first
        for heading, items in (("heading_attention", issues + warnings), ("heading_good", healthy),
                               ("heading_other", info)):
            if items:
                blocks.append(HeadingBlock(t(heading), len(items)))
                blocks += [CardBlock(r, self.run_action) for r in items]

        first_time = not self.results_shown
        self.health_list.set_blocks(blocks, fade=not first_time)    # at start-up the splash does the reveal
        if first_time:
            self.results_shown = True
            if self.splash:
                self.splash.set_status(t("preparing"), 0.9)
            self.maybe_end_splash()
        else:
            fade_in(self.summary, 450)

    def run_action(self, target, name):
        try:
            open_target(target)
            self.toast.show(t("opening"))
        except OSError:
            self.toast.show(t("open_failed"))

    # ------------------------------------------------------------ system specs

    def load_specs(self):
        if self.loading_specs:
            return
        self.loading_specs = True
        self.refresh_button.configure(state="disabled", text=t("loading_button"))
        self.copy_specs_button.configure(state="disabled")
        self.system_list.set_blocks([SkeletonBlock(i) for i in range(4)])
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
        self.refresh_button.configure(state="normal", text=t("refresh"))
        first_time = not self.specs_shown

        if isinstance(specs, Exception):
            blocks = [MessageBlock(t("specs_failed"), str(specs))]
        else:
            self.specs = specs
            self.copy_specs_button.configure(state="normal")
            blocks = [OverviewBlock(specs["overview"], self.copy_text)]
            blocks += [SpecBlock(title, rows, self.copy_text) for title, rows in specs["sections"]]
        self.system_list.set_blocks(blocks, fade=not first_time)

        if first_time:
            self.specs_shown = True
            self.maybe_end_splash()

    # ------------------------------------------------------------ copying

    def copy_text(self, text, message):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()          # makes sure Windows receives the clipboard contents
        self.toast.show(message)

    def build_report(self):
        lines = [t("report_title", app=APP_NAME, date=f"{self.last_scan:%Y-%m-%d %H:%M}"), ""]
        if self.score is not None:
            lines += [t("rating_report", score=self.score, word=rating_word(self.score)), ""]
        if self.specs:
            lines += [f"{label}: {value}" for label, value in self.specs["summary"]] + [""]
        for r in sorted(self.results, key=lambda r: STATUS_ORDER[r.status]):
            lines.append(f"[{t('status_' + r.status).upper()}] {r.title}: {r.summary}")
            lines += [f"    - {d}" for d in r.details]
        return "\n".join(lines)

    def copy_report(self):
        if self.results:
            self.copy_text(self.build_report(), t("report_copied"))

    def copy_specs(self):
        if not self.specs:
            return
        lines = [t("specs_title", app=APP_NAME), "", f"== {t('at_a_glance')} =="]
        lines += [f"    {title}: {value}" + (f"  ({detail})" if detail else "")
                  for title, value, detail in self.specs["overview"]]
        lines.append("")
        for title, rows in self.specs["sections"]:
            lines.append(f"== {title} ==")
            lines += [f"  {label}" if value is None else f"    {label}: {value}" for label, value in rows]
            lines.append("")
        self.copy_text("\n".join(lines), t("specs_copied"))

    # ------------------------------------------------------------ theme, shortcuts, settings

    def update_theme_button(self):
        theme = self.settings.get("theme", "System")
        self.theme_button.configure(text=f"{THEME_ICONS[theme]}  {t('theme_' + theme)}")

    def cycle_theme(self):
        if self.splash:
            return
        current = self.settings.get("theme", "System")
        theme = THEMES[(THEMES.index(current) + 1) % len(THEMES)]
        self.settings["theme"] = theme

        def change():
            ctk.set_appearance_mode(theme)     # also redraws the lists (see _set_appearance_mode)
            self.update_theme_button()

        # A picture of the old look fades away over the new one.
        self.run_crossfade(self, change, 420)

    def bind_shortcuts(self):
        self.bind("<F5>", lambda e: self.refresh_current())
        self.bind("<Control-r>", lambda e: self.refresh_current())
        self.bind("<Control-Key-1>", lambda e: self.show_page("Health"))
        self.bind("<Control-Key-2>", lambda e: self.show_page("System"))
        self.bind("<Control-Key-3>", lambda e: self.show_page("Settings"))
        self.bind("<Control-C>", lambda e: self.copy_report() if self.current_page == "Health" else self.copy_specs())

    def refresh_current(self):
        if self.splash:
            return
        if self.current_page == "Health":
            self.start_scan()
        elif self.current_page == "System":
            self.load_specs()

    def restore_window_position(self):
        geometry = self.settings.get("geometry", "")
        try:
            size, x, y = geometry.replace("+", " ").split()[:3] if "+" in geometry else (geometry, None, None)
            if x is not None and not (-50 < int(x) < self.winfo_screenwidth() - 100
                                      and -50 < int(y) < self.winfo_screenheight() - 100):
                geometry = size          # saved position is off-screen (monitor unplugged?)
            self.geometry(geometry or "1000x920")
        except (ValueError, TypeError):
            self.geometry("1000x920")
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
