"""System tray icon and menu.

The menu is grouped by intent rather than by feature list: what the app is
doing now, what it responds to, the things you act on, then the things you
configure. The two gesture lines are deliberately disabled entries — they are
a cheat sheet, not commands, because the whole point of a global hotkey is
that you never open a menu to use it.
"""

import logging
from typing import Callable

import pystray

from i18n import t
from hotkey import describe
from icons import mic_icon

logger = logging.getLogger(__name__)

_ICON_SIZE = 128  # rendered large, downscaled by the OS — stays crisp

_ICONS = {
    "idle":       mic_icon(_ICON_SIZE, (80, 200, 80, 255)),
    "recording":  mic_icon(_ICON_SIZE, (220, 50, 50, 255)),
    "processing": mic_icon(_ICON_SIZE, (220, 160, 0, 255)),
    "speaking":   mic_icon(_ICON_SIZE, (60, 140, 255, 255)),
    "paused":     mic_icon(_ICON_SIZE, (130, 130, 130, 255)),
}


class TrayIcon:
    def __init__(self, config, on_settings: Callable, on_history: Callable,
                 on_fix_last: Callable, on_toggle_pause: Callable,
                 on_quit: Callable, dispatch: Callable):
        self._config = config
        self._on_settings = on_settings
        self._on_history = on_history
        self._on_fix_last = on_fix_last
        self._on_toggle_pause = on_toggle_pause
        self._on_quit = on_quit
        self._dispatch = dispatch

        self._status = t("state.idle")
        self._paused = False
        self._icon = pystray.Icon(
            name="voice-assistant",
            icon=_ICONS["idle"],
            title=t("app.name"),
            menu=self._build_menu(),
        )

    # ------------------------------------------------------------------ #
    # Menu
    # ------------------------------------------------------------------ #

    def _dictate_hint(self) -> str:
        keys = describe(self._config.get("hotkey_dictate"))
        mode = self._config.get("dictation_mode")
        suffix = t("hk.hold") if mode == "hold" else t("dict.mode.toggle").lower()
        return f"{t('tray.dictate')}:   {keys} ({suffix})"

    def _read_hint(self) -> str:
        if self._config.get("read_trigger") == "custom":
            keys = describe(self._config.get("hotkey_read"))
        else:
            keys = f"{describe(self._config.get('hotkey_dictate'))} ×2"
        return f"{t('tray.read')}:   {keys}"

    def _build_menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(lambda _i: f"● {self._status}", None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _i: self._dictate_hint(), None, enabled=False),
            pystray.MenuItem(lambda _i: self._read_hint(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            # default=True → plain left click on the tray icon opens the history
            pystray.MenuItem(lambda _i: t("tray.history"), self._menu_history,
                             default=True),
            pystray.MenuItem(lambda _i: t("tray.fix_last"), self._menu_fix_last),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                lambda _i: t("tray.resume") if self._paused else t("tray.pause"),
                self._menu_pause, checked=lambda _i: self._paused,
            ),
            pystray.MenuItem(lambda _i: t("tray.settings"), self._menu_settings),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _i: t("tray.quit"), self._menu_quit),
        )

    def _menu_settings(self, _icon, _item) -> None:
        self._dispatch(self._on_settings)

    def _menu_history(self, _icon, _item) -> None:
        self._dispatch(self._on_history)

    def _menu_fix_last(self, _icon, _item) -> None:
        self._dispatch(self._on_fix_last)

    def _menu_pause(self, _icon, _item) -> None:
        self._dispatch(self._on_toggle_pause)

    def _menu_quit(self, _icon, _item) -> None:
        self._dispatch(self._on_quit)

    # ------------------------------------------------------------------ #
    # Lifecycle / state
    # ------------------------------------------------------------------ #

    def run(self) -> None:
        logger.debug("Tray icon starting (detached)")
        self._icon.run_detached()

    def stop(self) -> None:
        self._icon.stop()

    def _apply(self, key: str, status: str) -> None:
        self._status = status
        self._icon.icon = _ICONS[key]
        self._icon.title = f"{t('app.name')} — {status}"

    def set_idle(self) -> None:
        if self._paused:
            self._apply("paused", t("state.paused"))
        else:
            self._apply("idle", t("state.idle"))

    def set_recording(self) -> None:
        self._apply("recording", t("state.recording"))

    def set_processing(self) -> None:
        self._apply("processing", t("state.transcribing"))

    def set_speaking(self) -> None:
        self._apply("speaking", t("state.speaking"))

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self.set_idle()

    def refresh(self) -> None:
        """Re-read config-derived labels (language, hotkeys) after Settings."""
        try:
            self._icon.menu = self._build_menu()
            self._icon.update_menu()
        except Exception:
            logger.debug("Tray menu refresh failed", exc_info=True)
        self.set_idle()

    def notify(self, title: str, message: str) -> None:
        if not self._config.get("show_notifications"):
            return
        if not self._icon.visible:
            return
        try:
            self._icon.notify(message, title)
        except Exception:
            logger.warning("Tray notification failed: %s — %s", title, message)
