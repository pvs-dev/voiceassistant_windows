"""First-run setup.

Without it the first experience is: press the key, speak, get a toast saying a
key is missing — failure discovered only after the attempt. Three steps put the
two decisions that can break dictation (microphone, recognition backend) in
front of the user before they ever try, and end on the gesture cheat sheet so
the app is usable the moment the window closes.
"""

import logging
import threading
from typing import Callable

import customtkinter as ctk
import sounddevice as sd

import autostart
from config import Config
from hotkey import describe
from i18n import LANGUAGE_NAMES, LANGUAGES, set_language, t

logger = logging.getLogger(__name__)

TOTAL_STEPS = 3


def _query_devices() -> list[tuple[int, str]]:
    result = []
    try:
        for i, dev in enumerate(sd.query_devices()):
            if dev["max_input_channels"] > 0:
                result.append((i, dev["name"]))
    except Exception:
        pass
    return result


class Onboarding:
    def __init__(self, config: Config, dispatch: Callable, on_done: Callable):
        self._config = config
        self._dispatch = dispatch
        self._on_done = on_done
        self._step = 0
        self._devices = _query_devices()

        self._win = ctk.CTkToplevel()
        self._win.title(t("onb.title"))
        self._win.geometry("560x480")
        self._win.resizable(False, False)
        self._win.protocol("WM_DELETE_WINDOW", self._finish)

        self._header = ctk.CTkLabel(self._win, text="", font=("", 11),
                                    text_color="gray55", anchor="w")
        self._header.pack(fill="x", padx=24, pady=(18, 0))
        self._title = ctk.CTkLabel(self._win, text="", font=("", 20, "bold"),
                                   anchor="w", justify="left", wraplength=500)
        self._title.pack(fill="x", padx=24, pady=(4, 12))

        self._body = ctk.CTkFrame(self._win, fg_color="transparent")
        self._body.pack(fill="both", expand=True, padx=24)

        footer = ctk.CTkFrame(self._win, fg_color="transparent")
        footer.pack(fill="x", padx=24, pady=18)
        self._next_btn = ctk.CTkButton(footer, text=t("onb.next"), width=170,
                                       command=self._next)
        self._next_btn.pack(side="right")
        self._back_btn = ctk.CTkButton(footer, text=t("onb.back"), width=100,
                                       fg_color="gray40", hover_color="gray30",
                                       command=self._back)
        self._back_btn.pack(side="right", padx=(0, 8))
        ctk.CTkButton(footer, text=t("onb.skip"), fg_color="transparent",
                      text_color="gray55", hover_color=("gray88", "gray26"),
                      width=140, command=self._finish).pack(side="left")

        self._render()
        self._win.focus()

    # ------------------------------------------------------------------ #

    def _clear(self) -> None:
        for child in self._body.winfo_children():
            child.destroy()

    def _render(self) -> None:
        self._clear()
        self._header.configure(text=t("onb.step", n=self._step + 1, total=TOTAL_STEPS))
        self._back_btn.configure(state="normal" if self._step else "disabled")
        self._next_btn.configure(
            text=t("onb.finish") if self._step == TOTAL_STEPS - 1 else t("onb.next"))
        [self._step_language, self._step_engine, self._step_ready][self._step]()

    def _next(self) -> None:
        self._commit()
        if self._step >= TOTAL_STEPS - 1:
            self._finish()
            return
        self._step += 1
        self._render()

    def _back(self) -> None:
        self._commit()
        self._step = max(0, self._step - 1)
        self._render()

    def _commit(self) -> None:
        """Persist whatever the current step collected, so Back never loses it."""
        if self._step == 0:
            lang = next((c for c, n in LANGUAGE_NAMES.items()
                         if n == self._ui_lang_var.get()), "ru")
            self._config.set("ui_language", lang)
            set_language(lang)
            index = next((i for i, n in self._devices if n == self._device_var.get()), None)
            self._config.set("audio_device", index)
        elif self._step == 1:
            online = self._engine_var.get() == t("dict.engine.online")
            if online:
                service = self._service_var.get()
                self._config.set("provider", "groq" if service == "Groq" else "gemini")
                key = self._key_entry.get().strip()
                if key:
                    self._config.set(
                        "groq_api_key" if service == "Groq" else "gemini_api_key", key)
            else:
                self._config.set("provider", "local")
        elif self._step == 2:
            autostart.set_enabled(bool(self._autostart.get()))

    def _finish(self) -> None:
        try:
            self._commit()
        except Exception:
            logger.debug("Onboarding commit failed", exc_info=True)
        self._config.set("first_run_done", True)
        try:
            self._win.destroy()
        except Exception:
            pass
        self._on_done()

    # ------------------------------------------------------------------ #
    # Steps
    # ------------------------------------------------------------------ #

    def _step_language(self) -> None:
        self._title.configure(text=t("onb.s1.head"))

        row = ctk.CTkFrame(self._body, fg_color="transparent")
        row.pack(fill="x", pady=8)
        ctk.CTkLabel(row, text=t("gen.ui_language"), width=170, anchor="w").pack(side="left")
        self._ui_lang_var = ctk.StringVar(
            value=LANGUAGE_NAMES.get(self._config.get("ui_language"), "Русский"))
        ctk.CTkOptionMenu(row, variable=self._ui_lang_var,
                          values=[LANGUAGE_NAMES[l] for l in LANGUAGES],
                          width=200, command=lambda _v: self._relabel()).pack(side="left")

        row = ctk.CTkFrame(self._body, fg_color="transparent")
        row.pack(fill="x", pady=8)
        ctk.CTkLabel(row, text=t("gen.mic"), width=170, anchor="w").pack(side="left")
        names = [n for _, n in self._devices] or ["—"]
        saved = self._config.get("audio_device")
        initial = next((n for i, n in self._devices if i == saved), names[0])
        self._device_var = ctk.StringVar(value=initial)
        ctk.CTkOptionMenu(row, variable=self._device_var, values=names,
                          width=280).pack(side="left")

        self._mic_btn = ctk.CTkButton(self._body, text=t("gen.mic_test"), width=170,
                                      command=self._test_mic)
        self._mic_btn.pack(anchor="w", padx=170, pady=(4, 0))
        self._mic_meter = ctk.CTkProgressBar(self._body, height=8, width=280)
        self._mic_meter.set(0)
        self._mic_meter.pack(anchor="w", padx=170, pady=(10, 0))
        self._mic_hint = ctk.CTkLabel(self._body, text="", text_color="gray55",
                                      font=("", 11), anchor="w")
        self._mic_hint.pack(anchor="w", padx=170, pady=(6, 0))

    def _relabel(self) -> None:
        """Switching the interface language mid-wizard should be visible at once."""
        lang = next((c for c, n in LANGUAGE_NAMES.items()
                     if n == self._ui_lang_var.get()), "ru")
        set_language(lang)
        self._config.set("ui_language", lang)
        self._win.title(t("onb.title"))
        # Deferred: _render() destroys the option menu whose callback we are in.
        self._win.after(10, self._render)

    def _test_mic(self) -> None:
        index = next((i for i, n in self._devices if n == self._device_var.get()), None)
        self._mic_btn.configure(state="disabled", text=t("gen.mic_testing"))
        self._mic_hint.configure(text="")

        def run():
            peak = 0.0
            try:
                data = sd.rec(16000 * 2, samplerate=16000, channels=1,
                              dtype="int16", device=index)
                sd.wait()
                peak = float(abs(data).max()) / 32768.0
            except Exception as e:
                self._dispatch(lambda: self._mic_result(None, str(e)))
                return
            self._dispatch(lambda: self._mic_result(peak, None))

        threading.Thread(target=run, daemon=True).start()

    def _mic_result(self, peak: float | None, err: str | None) -> None:
        try:
            self._mic_btn.configure(state="normal", text=t("gen.mic_test"))
            if err is not None:
                self._mic_hint.configure(text=f"⚠ {err}", text_color="#d9534f")
                return
            self._mic_meter.set(min(1.0, (peak or 0.0) * 3))
            if (peak or 0) < 0.02:
                self._mic_hint.configure(text=t("onb.mic_silent"), text_color="#d9534f")
            else:
                self._mic_hint.configure(text="✓ " + t("onb.mic_ok"), text_color="#4caf50")
        except Exception:
            pass

    def _step_engine(self) -> None:
        self._title.configure(text=t("onb.s2.head"))

        self._engine_var = ctk.StringVar(
            value=t("dict.engine.offline") if self._config.get("provider") == "local"
            else t("dict.engine.online"))
        ctk.CTkSegmentedButton(
            self._body, values=[t("dict.engine.online"), t("dict.engine.offline")],
            variable=self._engine_var, command=lambda _v: self._sync_engine(),
        ).pack(anchor="w", pady=(4, 12))

        self._online = ctk.CTkFrame(self._body, fg_color="transparent")
        ctk.CTkLabel(self._online, text=t("onb.s2.online_body"), anchor="w",
                     text_color="gray55", wraplength=480, justify="left"
                     ).pack(fill="x", pady=(0, 10))
        row = ctk.CTkFrame(self._online, fg_color="transparent")
        row.pack(fill="x", pady=4)
        ctk.CTkLabel(row, text=t("dict.service"), width=110, anchor="w").pack(side="left")
        self._service_var = ctk.StringVar(
            value="Groq" if self._config.get("provider") == "groq" else "Gemini")
        ctk.CTkSegmentedButton(row, values=["Gemini", "Groq"],
                               variable=self._service_var,
                               command=lambda _v: self._sync_key()).pack(side="left")
        row = ctk.CTkFrame(self._online, fg_color="transparent")
        row.pack(fill="x", pady=4)
        ctk.CTkLabel(row, text=t("dict.key"), width=110, anchor="w").pack(side="left")
        self._key_entry = ctk.CTkEntry(row, width=300, show="•")
        self._key_entry.pack(side="left")
        ctk.CTkButton(self._online, text=t("dict.key_get"), width=150, anchor="w",
                      fg_color="transparent", text_color=("#1f6aa5", "#6aa9e9"),
                      hover_color=("gray88", "gray26"),
                      command=self._open_key_page).pack(anchor="w", padx=106, pady=(2, 0))
        self._sync_key()

        self._offline = ctk.CTkFrame(self._body, fg_color="transparent")
        ctk.CTkLabel(self._offline, text=t("onb.s2.offline_body"), anchor="w",
                     text_color="gray55", wraplength=480, justify="left"
                     ).pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(self._offline, text=t("onb.s2.offline_note"), anchor="w",
                     text_color="gray55", wraplength=480, justify="left",
                     font=("", 11)).pack(fill="x")

        self._sync_engine()

    def _open_key_page(self) -> None:
        import webbrowser
        url = ("https://aistudio.google.com/apikey"
               if self._service_var.get() == "Gemini" else "https://console.groq.com/keys")
        try:
            webbrowser.open(url)
        except Exception:
            pass

    def _sync_key(self) -> None:
        key = self._config.get("groq_api_key" if self._service_var.get() == "Groq"
                               else "gemini_api_key") or ""
        self._key_entry.delete(0, "end")
        self._key_entry.insert(0, key)

    def _sync_engine(self) -> None:
        self._online.pack_forget()
        self._offline.pack_forget()
        if self._engine_var.get() == t("dict.engine.online"):
            self._online.pack(fill="x")
        else:
            self._offline.pack(fill="x")

    def _step_ready(self) -> None:
        self._title.configure(text=t("onb.s3.head"))

        ctk.CTkLabel(self._body, text=t("onb.s3.body"), anchor="w", justify="left",
                     wraplength=500).pack(fill="x", pady=(0, 10))

        keys = describe(self._config.get("hotkey_dictate"))
        card = ctk.CTkFrame(self._body)
        card.pack(fill="x")
        for left, right in (
            (t("tray.dictate"), f"{keys} — {t('hk.hold')}"),
            (t("tray.read"), f"{keys} ×2 — {t('hk.double_tap')}"),
            (t("set.cancel"), "Esc"),
        ):
            line = ctk.CTkFrame(card, fg_color="transparent")
            line.pack(fill="x", padx=14, pady=6)
            ctk.CTkLabel(line, text=left, width=160, anchor="w").pack(side="left")
            ctk.CTkLabel(line, text=right, anchor="w",
                         text_color="gray55").pack(side="left")

        ctk.CTkLabel(self._body, text=t("onb.s3.try"), anchor="w", justify="left",
                     text_color="gray55", wraplength=500).pack(fill="x", pady=(14, 0))

        self._autostart = ctk.CTkSwitch(self._body, text=t("gen.autostart"))
        self._autostart.select() if autostart.is_enabled() else self._autostart.deselect()
        self._autostart.pack(anchor="w", pady=(16, 0))
