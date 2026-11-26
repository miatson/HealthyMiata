"""
app.py - the window of HealthyMiata.

Run it with:  py app.py        (or build the .exe with build_exe.bat)

This file only puts things on screen:
  checks.py       does the health checks          (Health tab)
  specs.py        collects the PC's specs         (System tab)
  canvas_list.py  the scrolling lists, drawn on one canvas each (no ghosting)
  transitions.py  splash screen and cross-fades
  ui_effects.py   fast labels, small animations, tabs, pop-up messages
  theme.py        colours and font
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

from canvas_list import (CanvasList, CardBlock, HeadingBlock, MessageBlock, OverviewBlock, SkeletonBlock,
                         SpecBlock)
from checks import BAD, INFO, OK, WARN, CheckResult, run_all_checks
from specs import collect_specs
from theme import (BACKGROUND, BORDER, BORDER_STRONG, CARD, FONT_FAMILY, MUTED, PRIMARY, PRIMARY_HOVER,
                   PRIMARY_TEXT, SECONDARY, STATUS_ORDER, STATUS_STYLE, SUBTLE, TEXT)
from transitions import Splash, crossfade
from ui_effects import FastFrame, FastLabel, TabSwitcher, Toast, animate, blend, fade_in, resolve

APP_NAME = "HealthyMiata"
APP_VERSION = "0.7"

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
        self.results_shown = False      # first scan finished and drawn
        self.specs_shown = False        # specs finished (or failed) and drawn
        self.progress_value = 0.0
        self.progress_target = 0.0
        self.pulse_phase = 0.0
        self.loop_running = False
        self.current_page = None
        self.splash = None
        self.overlay = None             # the cross-fade currently running, if any

        # Layout (the footer is packed before the pages so it stays at the bottom)
        self.build_header()
        self.build_footer()
        self.pages = FastFrame(self, bg=BACKGROUND)
        self.pages.pack(fill="both", expand=True)
        self.health_page = self.build_health_page()
        self.system_page = self.build_system_page()
        self.toast = Toast(self, bg=PRIMARY, fg=PRIMARY_TEXT, family=FONT_FAMILY)

        self.show_page("Health", animated=False)
        self.bind_shortcuts()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.after(1, self.start_splash)
        self.after(100, self.start_scan)
        self.after(200, self.load_specs)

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

    # ------------------------------------------------------------ building blocks

    def text(self, parent, text, size=16, weight="normal", color=TEXT, bg=CARD, **kwargs):
        return FastLabel(parent, text=text, size=size, weight=weight, color=color, bg=bg, **kwargs)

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
        page = FastFrame(self.pages, bg=BACKGROUND)

        self.summary = ctk.CTkFrame(page, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=14,
                                    bg_color=BACKGROUND)
        self.summary.pack(fill="x", padx=36, pady=(0, 10))
        top_row = FastFrame(self.summary, bg=CARD)
        top_row.pack(fill="x", padx=24, pady=(18, 0))
        self.summary_dot = self.text(top_row, "●", size=20, color=STATUS_STYLE[INFO]["color"])
        self.summary_dot.pack(side="left", padx=(0, 12))
        self.summary_title = self.text(top_row, "Getting ready…", size=24, weight="bold")
        self.summary_title.pack(side="left")
        self.summary_text = self.text(self.summary, "", size=16, color=SECONDARY)
        self.summary_text.pack(fill="x", padx=(26, 26), pady=(2, 20))
        self.progress = ctk.CTkProgressBar(self.summary, height=4, corner_radius=2,
                                           progress_color=PRIMARY, fg_color=SUBTLE)
        self.progress.set(0)

        self.health_list = CanvasList(page)
        self.health_list.pack(fill="both", expand=True, padx=24, pady=(0, 8))
        return page

    def build_system_page(self):
        page = FastFrame(self.pages, bg=BACKGROUND)
        self.text(page, "Everything you need when fixing, upgrading or asking for help.  Click any value to copy it.",
                  size=15, color=MUTED, bg=BACKGROUND).pack(fill="x", padx=38, pady=(0, 4))
        self.system_list = CanvasList(page)
        self.system_list.pack(fill="both", expand=True, padx=24, pady=(0, 8))
        return page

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
            self.after(20000, self.end_splash)      # safety net: never stay on the splash forever
        except Exception:
            self.splash = None
        finally:
            self.attributes("-alpha", 1.0)          # the app underneath may now become visible
            self.make_window_opaque()

    def maybe_end_splash(self):
        """Called whenever something finishes loading. The splash only goes away once BOTH
        tabs are fully built, so you never see anything half-loaded."""
        if self.results_shown and self.specs_shown:
            self.prepare_hidden_page()
            self.update()                           # let Windows paint everything (still under the splash)
            self.end_splash()

    def end_splash(self):
        if self.splash and not self.splash.closed:
            self.splash.finish(on_done=lambda: setattr(self, "splash", None))

    def prepare_hidden_page(self):
        """Lay out the tab that isn't showing, so switching to it later is instant.
        It's placed just outside the visible area for a moment (you never see it)."""
        hidden = self.system_page if self.current_page == "Health" else self.health_page
        hidden_list = self.system_list if hidden is self.system_page else self.health_list
        hidden.place(relx=1.0, rely=0, relwidth=1, relheight=1)
        self.update_idletasks()
        hidden_list.relayout()
        hidden.place_forget()

    # ------------------------------------------------------------ tabs

    def show_page(self, name, animated=True):
        if name == self.current_page:
            return
        pages = {"Health": self.health_page, "System": self.system_page}
        lists = {"Health": self.health_list, "System": self.system_list}
        actions = {"Health": self.health_actions, "System": self.system_actions}
        old = self.current_page
        self.current_page = name

        def switch():
            if old:
                pages[old].place_forget()
                actions[old].pack_forget()
            actions[name].pack(side="right")
            pages[name].place(relx=0, rely=0, relwidth=1, relheight=1)
            self.update_idletasks()
            if lists[name].canvas.winfo_width() != lists[name].width:   # window was resized meanwhile
                lists[name].relayout()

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

    # ------------------------------------------------------------ health scan

    def start_scan(self):
        if self.scanning:
            return
        self.scanning = True
        self.scan_started = time.perf_counter()
        self.scan_button.configure(state="disabled", text="Scanning…")
        self.copy_report_button.configure(state="disabled")

        self.health_list.set_blocks([SkeletonBlock(i) for i in range(4)])
        self.summary_title.configure(text="Scanning your PC…")
        self.summary_text.configure(text="Reading system logs and hardware status")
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
            results = [CheckResult("Scan", INFO, "The scan couldn't finish.", details=[str(error)])]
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
            text=f"{len(issues)} issues  ·  {len(warnings)} warnings  ·  {len(healthy)} OK"
                 f"        Scanned at {self.last_scan:%H:%M} in {elapsed:.0f} s")
        self.summary_dot.color = STATUS_STYLE[status]["color"]
        self.summary_dot.configure(fg=self.summary_dot.color)

        blocks = []
        for heading, items in (("Needs attention", issues + warnings), ("Looks good", healthy), ("Other", info)):
            if items:
                blocks.append(HeadingBlock(heading, len(items)))
                blocks += [CardBlock(r, self.run_action) for r in items]

        first_time = not self.results_shown
        self.health_list.set_blocks(blocks, fade=not first_time)    # at start-up the splash does the reveal
        if first_time:
            self.results_shown = True
            if self.splash:
                self.splash.set_status("Preparing your results…", 0.9)
            self.maybe_end_splash()
        else:
            fade_in(self.summary, 450)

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
        self.refresh_button.configure(state="disabled", text="Loading…")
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
        self.refresh_button.configure(state="normal", text="Refresh")
        first_time = not self.specs_shown

        if isinstance(specs, Exception):
            blocks = [MessageBlock("Couldn't read your PC's specs", str(specs))]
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
        lines = [f"{APP_NAME} report  —  {self.last_scan:%Y-%m-%d %H:%M}", ""]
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
        lines = [f"{APP_NAME} — PC specs", "", "== At a glance =="]
        lines += [f"    {title}: {value}" + (f"  ({detail})" if detail else "")
                  for title, value, detail in self.specs["overview"]]
        lines.append("")
        for title, rows in self.specs["sections"]:
            lines.append(f"== {title} ==")
            lines += [f"  {label}" if value is None else f"    {label}: {value}" for label, value in rows]
            lines.append("")
        self.copy_text("\n".join(lines), "Specs copied to clipboard")

    # ------------------------------------------------------------ theme, shortcuts, settings

    def update_theme_button(self):
        theme = self.settings.get("theme", "System")
        self.theme_button.configure(text=f"{THEME_ICONS[theme]}  {theme}")

    def cycle_theme(self):
        if self.splash:
            return
        current = self.settings.get("theme", "System")
        theme = THEMES[(THEMES.index(current) + 1) % len(THEMES)]
        self.settings["theme"] = theme

        def change():
            ctk.set_appearance_mode(theme)     # also redraws both lists (see _set_appearance_mode)
            self.update_theme_button()

        # A picture of the old look fades away over the new one.
        self.run_crossfade(self, change, 420)

    def bind_shortcuts(self):
        self.bind("<F5>", lambda e: self.refresh_current())
        self.bind("<Control-r>", lambda e: self.refresh_current())
        self.bind("<Control-Key-1>", lambda e: self.show_page("Health"))
        self.bind("<Control-Key-2>", lambda e: self.show_page("System"))
        self.bind("<Control-C>", lambda e: self.copy_report() if self.current_page == "Health" else self.copy_specs())

    def refresh_current(self):
        if self.splash:
            return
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
