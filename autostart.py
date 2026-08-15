"""Run-at-login registration.

Uses the per-user Run key rather than a Startup-folder shortcut: no admin
rights, no stray .lnk to go stale, and it survives the app folder being moved
as long as the user re-toggles it. A tray utility that has to be launched by
hand every morning is a tray utility people stop using.
"""

import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_VALUE_NAME = "VoiceAssistant"


def _command() -> str:
    """Command line that relaunches this app the way it is running now."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    script = Path(__file__).with_name("main.py")
    # pythonw keeps the console window from flashing on login.
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    launcher = pythonw if pythonw.exists() else exe
    return f'"{launcher}" "{script}"'


def is_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, _VALUE_NAME)
            return bool(value)
    except FileNotFoundError:
        return False
    except OSError as e:
        logger.debug("Autostart check failed: %s", e)
        return False


def set_enabled(enabled: bool) -> bool:
    """Returns True when the registry now matches the request."""
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, _VALUE_NAME, 0, winreg.REG_SZ, _command())
            else:
                try:
                    winreg.DeleteValue(key, _VALUE_NAME)
                except FileNotFoundError:
                    pass
        logger.info("Autostart %s", "enabled" if enabled else "disabled")
        return True
    except OSError as e:
        logger.warning("Could not change autostart: %s", e)
        return False
