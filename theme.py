"""
theme.py - HealthyMiata's colours and font, shared by every part of the window.

Every colour is a pair: (light mode, dark mode).
Light mode is a warm beige, dark mode a deep charcoal.
"""

from checks import BAD, INFO, OK, WARN

FONT_FAMILY = "Segoe UI"

BACKGROUND    = ("#f3ede2", "#0b0c0e")
CARD          = ("#fbf8f2", "#131417")
BORDER        = ("#e7dece", "#212328")
BORDER_STRONG = ("#d5c8b2", "#2f3238")
SUBTLE        = ("#f0e9dc", "#1b1d21")   # "How to fix" box, tiles, loading placeholders
TEXT          = ("#2a251f", "#eceef1")
SECONDARY     = ("#5a5145", "#b1b7c0")   # summaries and details
MUTED         = ("#76695a", "#9da4ae")   # labels, hints (contrast raised for readability)
HOVER_GLOW    = ("#3a332a", "#ffffff")   # colour of the soft outline around whatever the mouse is over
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
