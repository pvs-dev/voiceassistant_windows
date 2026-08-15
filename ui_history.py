"""History window and the fix-and-learn dialog.

Correcting a phrase is a history action, not a settings action, so both live
here. `show_fix` is also reachable straight from the tray for the most recent
phrase, which is the shortcut people reach for most.
"""

import logging
import time
from typing import Callable

import customtkinter as ctk

from history import History
from i18n import t
from vocabulary import Vocabulary

logger = logging.getLogger(__name__)

_PREVIEW_CHARS = 240

_window: "HistoryWindow | None" = None


def show_history(history: History, vocab: Vocabulary, on_paste: Callable[[str], None],
                 on_copy: Callable[[str], None]) -> None:
    global _window
    if _window is not None:
        try:
            _window.focus()
            _window.refresh()
            return
        except Exception:
            _window = None
    _window = HistoryWindow(history, vocab, on_paste, on_copy)


def show_fix(vocab: Vocabulary, text: str, on_saved: Callable[[str], None] | None = None) -> None:
    FixDialog(vocab, text, on_saved)


def _format_time(ts: float) -> str:
    if time.time() - ts < 60:
        return t("hist.just_now")
    return time.strftime("%d.%m %H:%M", time.localtime(ts))


class HistoryWindow:
    def __init__(self, history: History, vocab: Vocabulary,
                 on_paste: Callable[[str], None], on_copy: Callable[[str], None]):
        self._history = history
        self._vocab = vocab
        self._on_paste = on_paste
        self._on_copy = on_copy

        self._win = ctk.CTkToplevel()
        self._win.title(t("hist.title"))
        self._win.geometry("560x560")
        self._win.minsize(440, 320)
        self._win.protocol("WM_DELETE_WINDOW", self._close)

        self._list = ctk.CTkScrollableFrame(self._win, fg_color="transparent")
        self._list.pack(fill="both", expand=True, padx=12, pady=(12, 0))

        footer = ctk.CTkFrame(self._win, fg_color="transparent")
        footer.pack(fill="x", padx=12, pady=12)
        ctk.CTkButton(footer, text=t("hist.close"), width=100,
                      command=self._close).pack(side="right")
        self._clear_btn = ctk.CTkButton(footer, text=t("hist.clear"), width=120,
                                        fg_color="transparent", border_width=1,
                                        text_color=("gray30", "gray70"),
                                        command=self._on_clear)
        self._clear_btn.pack(side="left")

        self.refresh()
        self._win.focus()

    # ------------------------------------------------------------------ #

    def refresh(self) -> None:
        for child in self._list.winfo_children():
            child.destroy()

        entries = self._history.entries()
        self._clear_btn.configure(state="normal" if entries else "disabled")

        if not entries:
            ctk.CTkLabel(self._list, text=t("hist.empty"), text_color="gray55",
                         font=("", 12), wraplength=440, justify="left"
                         ).pack(anchor="w", pady=40, padx=8)
            return

        for index, entry in enumerate(entries):
            self._build_card(index, entry)

    def _build_card(self, index: int, entry: dict) -> None:
        card = ctk.CTkFrame(self._list)
        card.pack(fill="x", pady=(0, 8))

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(8, 0))
        ctk.CTkLabel(head, text=_format_time(entry.get("ts", 0)),
                     text_color="gray55", font=("", 10)).pack(side="left")

        text = entry.get("text", "")
        preview = text if len(text) <= _PREVIEW_CHARS else text[:_PREVIEW_CHARS] + "…"
        ctk.CTkLabel(card, text=preview, justify="left", anchor="w",
                     wraplength=470).pack(fill="x", padx=12, pady=(2, 6))

        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkButton(actions, text=t("hist.paste"), width=76, height=26,
                      command=lambda tx=text: self._paste(tx)).pack(side="left")
        ctk.CTkButton(actions, text=t("hist.copy"), width=88, height=26,
                      fg_color="transparent", border_width=1,
                      text_color=("gray20", "gray85"),
                      command=lambda tx=text: self._copy(tx)).pack(side="left", padx=6)
        ctk.CTkButton(actions, text=t("hist.fix"), width=84, height=26,
                      fg_color="transparent", border_width=1,
                      text_color=("gray20", "gray85"),
                      command=lambda i=index, tx=text: self._fix(i, tx)).pack(side="left")
        ctk.CTkButton(actions, text="✕", width=28, height=26,
                      fg_color="transparent", hover_color=("gray80", "gray30"),
                      text_color="gray55",
                      command=lambda i=index: self._delete(i)).pack(side="right")

    # ------------------------------------------------------------------ #

    def _paste(self, text: str) -> None:
        self._close()
        self._on_paste(text)

    def _copy(self, text: str) -> None:
        self._on_copy(text)

    def _fix(self, index: int, text: str) -> None:
        def saved(corrected: str) -> None:
            self._history.replace(index, corrected)
            self.refresh()
        show_fix(self._vocab, text, saved)

    def _delete(self, index: int) -> None:
        self._history.remove(index)
        self.refresh()

    def _on_clear(self) -> None:
        self._history.clear()
        self.refresh()

    def focus(self) -> None:
        self._win.lift()
        self._win.focus_force()

    def _close(self) -> None:
        global _window
        _window = None
        try:
            self._win.destroy()
        except Exception:
            pass


class FixDialog:
    """Edit a phrase; the diff against the original becomes a learned rule."""

    def __init__(self, vocab: Vocabulary, text: str,
                 on_saved: Callable[[str], None] | None = None):
        self._vocab = vocab
        self._original = text
        self._on_saved = on_saved

        self._win = ctk.CTkToplevel()
        self._win.title(t("fix.title"))
        self._win.geometry("480x280")
        self._win.resizable(False, False)
        self._win.grab_set()

        ctk.CTkLabel(self._win, text=t("fix.hint"), justify="left",
                     text_color="gray55", font=("", 11)
                     ).pack(anchor="w", padx=16, pady=(14, 6))

        self._box = ctk.CTkTextbox(self._win, height=130)
        self._box.pack(padx=16, pady=(0, 10), fill="both", expand=True)
        self._box.insert("1.0", text)
        self._box.focus()

        btns = ctk.CTkFrame(self._win, fg_color="transparent")
        btns.pack(padx=16, pady=(0, 14), fill="x")
        ctk.CTkButton(btns, text=t("set.cancel"), width=100, fg_color="gray40",
                      hover_color="gray30", command=self._close).pack(side="right", padx=(6, 0))
        ctk.CTkButton(btns, text=t("fix.save"), width=170,
                      command=self._on_save).pack(side="right")

        self._win.focus()

    def _on_save(self) -> None:
        corrected = self._box.get("1.0", "end").strip()
        try:
            learned = self._vocab.learn(self._original, corrected)
            logger.info("Fix phrase: learned=%s", learned)
        except Exception as e:
            logger.warning("learn() failed: %s", e)
        if self._on_saved and corrected:
            self._on_saved(corrected)
        self._close()

    def _close(self) -> None:
        try:
            self._win.destroy()
        except Exception:
            pass
