"""Floating status indicator, pinned to the bottom centre of the screen.

The tray icon is the wrong place for transient feedback: on Windows 11 it is
hidden in the overflow flyout by default, so "am I actually recording?" has no
answer. This is a small always-on-top pill showing an elapsed timer and a live
input meter, so a dead microphone is obvious within a second.

It used to anchor to the text caret, falling back to the mouse pointer when the
focused control exposed none (browsers, Electron apps, canvas editors). That
made it land somewhere different almost every time — the fallback fired far more
often than expected. A fixed spot you learn once beats a clever one you have to
re-find, so it now always sits centre-bottom of the monitor you are working on.

The window is created with WS_EX_NOACTIVATE and never calls focus(): stealing
focus would break the whole point of the app, which is pasting into whatever
window was active.
"""

import ctypes
import logging
import tkinter as tk
from ctypes import wintypes

from i18n import t

logger = logging.getLogger(__name__)

_GWL_EXSTYLE = -20
_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_TOPMOST = 0x00000008

_BG = "#1c1c1e"
_BORDER = "#48484a"       # one hairline of separation from whatever is behind
_FG = "#f2f2f7"
_DIM = "#8e8e93"
_REC = "#ff453a"
_BUSY = "#ff9f0a"
_SPEAK = "#0a84ff"
_METER_BG = "#3a3a3c"

_BORDER_PX = 1
_CORNER_RADIUS = 14       # only used by the SetWindowRgn fallback

# DWM window attributes (Windows 11). Rounding via DWM is composited, so the
# corners are anti-aliased and match the rest of the shell; clipping the window
# region by hand is the fallback and looks visibly jagged next to it.
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_BORDER_COLOR = 34
_DWMWCP_ROUND = 2

# Gap between the pill and the bottom edge, as a fraction of screen height.
# Roughly a tenth: clear of the taskbar on any resolution, still out of the way.
_BOTTOM_GAP_DIVISOR = 10

_MONITOR_DEFAULTTOPRIMARY = 1
_MDT_EFFECTIVE_DPI = 0

# Layout in logical pixels at 100%; everything is multiplied by the monitor's
# DPI scale when the pill is built.
_PAD_X, _PAD_Y = 13, 9
_DOT_SIZE = 10
_METER_W, _METER_H = 120, 4
_FONT_LABEL_PX = 13
_FONT_HINT_PX = 11


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]


def _hex_to_colorref(colour: str) -> int:
    """#rrggbb -> Win32 COLORREF, which is 0x00bbggrr."""
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return (b << 16) | (g << 8) | r


def _round_corners(hwnd: int, width: int, height: int) -> None:
    """Round the window corners, preferring the compositor's own rounding."""
    try:
        dwm = ctypes.windll.dwmapi
        pref = ctypes.c_int(_DWMWCP_ROUND)
        rounded = dwm.DwmSetWindowAttribute(
            hwnd, _DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(pref), ctypes.sizeof(pref)) == 0
        if rounded:
            colour = ctypes.c_int(_hex_to_colorref(_BORDER))
            dwm.DwmSetWindowAttribute(hwnd, _DWMWA_BORDER_COLOR,
                                      ctypes.byref(colour), ctypes.sizeof(colour))
            return
    except Exception:
        logger.debug("DWM rounding unavailable", exc_info=True)

    # Pre-Windows-11 fallback: clip the window to a rounded rectangle. Aliased,
    # but better than square corners on a floating pill.
    try:
        radius = max(_CORNER_RADIUS, min(width, height) // 3)
        region = ctypes.windll.gdi32.CreateRoundRectRgn(
            0, 0, width + 1, height + 1, radius, radius)
        ctypes.windll.user32.SetWindowRgn(hwnd, region, True)
    except Exception:
        logger.debug("Could not clip the HUD to rounded corners", exc_info=True)


def _active_monitor() -> int:
    user32 = ctypes.windll.user32
    return user32.MonitorFromWindow(user32.GetForegroundWindow(),
                                    _MONITOR_DEFAULTTOPRIMARY)


def _active_monitor_rect(fallback_w: int, fallback_h: int) -> tuple[int, int, int, int]:
    """Bounds of the monitor holding the foreground window, as
    (left, top, width, height).

    tkinter's winfo_screen* only ever reports the primary monitor, which would
    put the indicator on the wrong display for anyone working on a second one.
    """
    try:
        user32 = ctypes.windll.user32
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if user32.GetMonitorInfoW(_active_monitor(), ctypes.byref(info)):
            r = info.rcMonitor
            return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        logger.debug("Could not query the active monitor", exc_info=True)
    return 0, 0, fallback_w, fallback_h


def _active_monitor_scale() -> float:
    """DPI scale of the monitor we are about to draw on, 1.0 == 96 dpi.

    The process is per-monitor DPI aware (see `main._enable_dpi_awareness`), so
    nothing is scaled for us: sizes here are physical pixels and this factor is
    what keeps the pill the same apparent size on a 100% and a 150% display.
    """
    try:
        dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
        if ctypes.windll.shcore.GetDpiForMonitor(
                _active_monitor(), _MDT_EFFECTIVE_DPI,
                ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
            return max(1.0, dpi_x.value / 96.0)
    except Exception:
        logger.debug("Could not read the monitor DPI", exc_info=True)
    return 1.0


class Hud:
    """Owned by the app and driven entirely from the tkinter main thread."""

    def __init__(self, root: tk.Tk, level_fn, elapsed_fn):
        self._root = root
        self._level_fn = level_fn
        self._elapsed_fn = elapsed_fn
        self._win: tk.Toplevel | None = None
        self._tick_id: str | None = None
        self._mode = ""
        self._placed_width = 0
        self._scale = 1.0

    def _px(self, value: float) -> int:
        """Logical pixels -> physical, for the monitor the pill is drawn on."""
        return max(1, round(value * self._scale))

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def show_recording(self) -> None:
        self._show("recording")

    def show_transcribing(self) -> None:
        self._show("transcribing")

    def show_speaking(self) -> None:
        self._show("speaking")

    def hide(self) -> None:
        if self._tick_id is not None:
            try:
                self._root.after_cancel(self._tick_id)
            except Exception:
                pass
            self._tick_id = None
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
            self._win = None
        self._mode = ""

    # ------------------------------------------------------------------ #
    # Construction
    # ------------------------------------------------------------------ #

    def _show(self, mode: str) -> None:
        self._mode = mode
        scale = _active_monitor_scale()
        if self._win is not None and abs(scale - self._scale) > 0.01:
            # Moved to a display with different scaling; sizes are baked into
            # the widgets, so rebuild rather than try to resize in place.
            self.hide()
            self._mode = mode
        if self._win is None:
            self._scale = scale
            self._build()
        self._render()      # size to the new text before centring on it
        self._position()
        if self._tick_id is None:
            self._tick()

    def _build(self) -> None:
        win = tk.Toplevel(self._root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        # The window background *is* the border: the body sits inside it with a
        # one-pixel inset, so the ring follows the rounded corners for free.
        win.configure(bg=_BORDER)
        # A borderless tk window still grabs activation on Windows; strip it
        # before the window is ever mapped.
        try:
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
            style = ctypes.windll.user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(
                hwnd, _GWL_EXSTYLE,
                style | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW | _WS_EX_TOPMOST,
            )
        except Exception:
            logger.debug("Could not set HUD window styles", exc_info=True)

        px = self._px
        dot = px(_DOT_SIZE)
        self._meter_px = px(_METER_W)
        meter_h = px(_METER_H)

        body = tk.Frame(win, bg=_BG, padx=px(_PAD_X), pady=px(_PAD_Y))
        body.pack(padx=px(_BORDER_PX), pady=px(_BORDER_PX))

        self._dot = tk.Canvas(body, width=dot, height=dot, bg=_BG,
                              highlightthickness=0)
        # Anchored to the top and nudged onto the title's line: centred in the
        # body it floats level with the meter and reads as unrelated to the text.
        self._dot.pack(side="left", padx=(0, px(9)), anchor="n", pady=(px(5), 0))
        self._dot_id = self._dot.create_oval(1, 1, dot - 1, dot - 1,
                                             fill=_REC, outline="")

        text_col = tk.Frame(body, bg=_BG)
        text_col.pack(side="left")

        # Negative font sizes are pixels in Tk. Points would be converted using
        # Tk's own scaling, which follows the *system* DPI — wrong on a machine
        # whose monitors run at different scales.
        self._label = tk.Label(text_col, text="", bg=_BG, fg=_FG,
                               font=("Segoe UI", -px(_FONT_LABEL_PX), "bold"),
                               anchor="w")
        self._label.pack(anchor="w")

        self._meter = tk.Canvas(text_col, width=self._meter_px, height=meter_h,
                                bg=_METER_BG, highlightthickness=0)
        self._meter.pack(anchor="w", pady=(px(5), 0))
        self._meter_bar = self._meter.create_rectangle(0, 0, 0, meter_h,
                                                       fill=_REC, outline="")

        self._hint = tk.Label(text_col, text="", bg=_BG, fg=_DIM,
                              font=("Segoe UI", -px(_FONT_HINT_PX)), anchor="w")
        self._hint.pack(anchor="w", pady=(px(3), 0))

        self._win = win
        self._apply_corners()

    def _apply_corners(self) -> None:
        """Re-applied whenever the pill resizes: the fallback clips to a fixed
        rectangle, so a stale region would crop the widened text."""
        if self._win is None:
            return
        try:
            self._win.update_idletasks()
            hwnd = (ctypes.windll.user32.GetParent(self._win.winfo_id())
                    or self._win.winfo_id())
            _round_corners(hwnd, self._win.winfo_width(), self._win.winfo_height())
        except Exception:
            logger.debug("Could not round the HUD corners", exc_info=True)

    def _position(self) -> None:
        if self._win is None:
            return
        self._win.update_idletasks()
        w = self._win.winfo_width() or 190
        h = self._win.winfo_height() or 54
        left, top, sw, sh = _active_monitor_rect(self._win.winfo_screenwidth(),
                                                 self._win.winfo_screenheight())
        x = left + (sw - w) // 2
        y = top + sh - h - sh // _BOTTOM_GAP_DIVISOR
        self._win.geometry(f"+{x}+{y}")
        if w != self._placed_width:
            self._apply_corners()
        self._placed_width = w

    # ------------------------------------------------------------------ #
    # Rendering
    # ------------------------------------------------------------------ #

    def _render(self) -> None:
        if self._win is None:
            return
        if self._mode == "recording":
            secs = int(self._elapsed_fn())
            self._label.configure(text=f"{t('hud.recording')}  {secs // 60}:{secs % 60:02d}")
            self._hint.configure(text=t("hud.cancel"))
            self._dot.itemconfigure(self._dot_id, fill=_REC)
            self._meter.itemconfigure(self._meter_bar, fill=_REC)
            level = max(0.0, min(1.0, self._level_fn()))
            self._meter.coords(self._meter_bar, 0, 0,
                               int(self._meter_px * level), self._px(_METER_H))
        elif self._mode == "transcribing":
            self._label.configure(text=t("hud.transcribing"))
            self._hint.configure(text="")
            self._dot.itemconfigure(self._dot_id, fill=_BUSY)
            self._meter.itemconfigure(self._meter_bar, fill=_BUSY)
            self._pulse()
        elif self._mode == "speaking":
            self._label.configure(text=t("hud.speaking"))
            self._hint.configure(text=t("hud.cancel"))
            self._dot.itemconfigure(self._dot_id, fill=_SPEAK)
            self._meter.itemconfigure(self._meter_bar, fill=_SPEAK)
            self._pulse()

    def _pulse(self) -> None:
        """Indeterminate sweep for the states that have nothing to measure."""
        full = self._meter_px
        x0, _, x1, _ = self._meter.coords(self._meter_bar)
        width = self._px(36)
        x0 = 0 if x1 >= full else x0 + self._px(6)
        self._meter.coords(self._meter_bar, x0, 0, min(full, x0 + width),
                           self._px(_METER_H))

    def _tick(self) -> None:
        if self._win is None:
            self._tick_id = None
            return
        self._render()
        # The timer text widens at 0:09 -> 0:10 and again past a minute; re-centre
        # when that happens, but never on every frame or the pill would jitter.
        if self._win.winfo_width() != self._placed_width:
            self._position()
        self._tick_id = self._root.after(60, self._tick)
