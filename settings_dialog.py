"""Settings window.

Organised by what the user is trying to do — dictate, be understood, be read
to, general behaviour — rather than by which module implements it. The old
API/Local split leaked the architecture into the UI: both tabs were the same
task ("how my speech gets recognised") with the choice between them living on
one of them. Here that is a single Online/Offline switch with the relevant
panel underneath, the pattern the TTS tab already used.

Engineering vocabulary (provider, compute type, int8_float16) is demoted to an
"Advanced" disclosure; the top level speaks in outcomes (Online/Offline,
Fast/Balanced/Best).
"""

import logging
import os
import threading
from pathlib import Path
from typing import Callable

import customtkinter as ctk
import numpy as np
import sounddevice as sd

import autostart
from config import APP_VERSION, CONFIG_PATH, Config
from hotkey import DEFAULT_DICTATE_HOTKEY, describe
from i18n import LANGUAGE_NAMES, LANGUAGES, t
from vocabulary import Vocabulary

logger = logging.getLogger(__name__)

ctk.set_default_color_theme("blue")

LOCAL_MODELS = ["tiny", "base", "small", "medium", "large-v3",
                "large-v3-turbo", "distil-large-v3",
                "parakeet-tdt-0.6b-v3", "parakeet-tdt-0.6b-v2"]
LOCAL_DEVICES = ["auto", "cpu", "cuda"]
LOCAL_COMPUTE = ["default", "int8", "float16", "int8_float16"]

# Plain-language quality presets -> concrete model ids.
QUALITY_MODELS = {"fast": "small", "balanced": "large-v3-turbo", "best": "large-v3"}
MODEL_QUALITY = {v: k for k, v in QUALITY_MODELS.items()}

EDGE_VOICES = ["ru-RU-DmitryNeural", "ru-RU-SvetlanaNeural",
               "en-US-AndrewMultilingualNeural", "en-US-AvaMultilingualNeural",
               "en-US-BrianMultilingualNeural", "en-US-EmmaMultilingualNeural"]
TTS_RATES = ["-50%", "-25%", "-10%", "+0%", "+10%", "+25%", "+50%", "+100%"]
TTS_VOLUMES = ["-50%", "-25%", "-10%", "+0%", "+10%", "+25%", "+50%"]
TTS_PITCHES = ["-50Hz", "-25Hz", "-10Hz", "+0Hz", "+10Hz", "+25Hz", "+50Hz"]
PIPER_RU_VOICES = ["ru_RU-dmitri-medium", "ru_RU-denis-medium",
                   "ru_RU-irina-medium", "ru_RU-ruslan-medium"]
PIPER_EN_VOICES = ["en_US-hfc_male-medium", "en_US-hfc_female-medium",
                   "en_US-amy-medium", "en_US-lessac-medium", "en_GB-alan-medium"]

SAMPLE_RATES = ["16000", "22050", "44100", "48000"]

# Speech languages worth offering explicitly; anything else can stay on auto.
SPEECH_LANGUAGES = [
    ("layout", "dict.language.layout"),
    ("", "dict.language.auto"), ("ru", "Русский"), ("en", "English"),
    ("uk", "Українська"), ("de", "Deutsch"), ("fr", "Français"),
    ("es", "Español"), ("it", "Italiano"), ("pl", "Polski"),
    ("tr", "Türkçe"), ("zh", "中文"), ("ja", "日本語"),
]

TTS_PREVIEW_TEXT = "Привет! Это проверка голоса. И немного английского: Gemini, Groq, Product Owner."

_dialog_instance: "SettingsDialog | None" = None


# ---------------------------------------------------------------------- #
# Model / voice cache helpers
# ---------------------------------------------------------------------- #

def _piper_dir() -> Path:
    from tts import PIPER_DIR
    return PIPER_DIR


def _piper_cached(name: str) -> bool:
    return (_piper_dir() / f"{name}.onnx").exists()


def _download_piper_voice(name: str) -> None:
    from piper import download_voices as dv
    _piper_dir().mkdir(parents=True, exist_ok=True)
    dv.download_voice(name, _piper_dir())


def _download_local_model(name: str) -> None:
    """Fetch + initialise a local model so it is cached on disk. Blocking."""
    from transcriber import _PARAKEET_MODELS
    if name in _PARAKEET_MODELS:
        import onnx_asr
        onnx_asr.load_model("nemo-" + name)
    else:
        from faster_whisper import WhisperModel
        # Download is device-agnostic; CPU/int8 just materialises the weights.
        WhisperModel(name, device="cpu", compute_type="int8")


def _repo_id_for(name: str) -> str | None:
    from transcriber import _PARAKEET_MODELS
    if name in _PARAKEET_MODELS:
        return f"istupakov/{name}-onnx"
    try:
        from faster_whisper.utils import _MODELS
        return _MODELS.get(name)
    except Exception:
        return None


def _scan_cached_models(names: list[str]) -> set[str]:
    try:
        from huggingface_hub import scan_cache_dir
        cached = {r.repo_id for r in scan_cache_dir().repos}
    except Exception:
        return set()
    return {n for n in names if (_repo_id_for(n) or "") in cached}


def _models_disk_usage() -> str:
    total = 0
    try:
        from huggingface_hub import scan_cache_dir
        total += scan_cache_dir().size_on_disk
    except Exception:
        pass
    try:
        for path in _piper_dir().glob("*"):
            if path.is_file():
                total += path.stat().st_size
    except Exception:
        pass
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if total < 1024:
            return f"{total:.0f} {unit}"
        total /= 1024
    return f"{total:.1f} ТБ"


def _open_folder(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))  # noqa: S606 — Windows shell open, intended
    except Exception as e:
        logger.warning("Could not open %s: %s", path, e)


def _open_url(url: str) -> None:
    import webbrowser
    try:
        webbrowser.open(url)
    except Exception as e:
        logger.warning("Could not open %s: %s", url, e)


def _query_devices() -> list[tuple[int, str]]:
    result = []
    try:
        for i, dev in enumerate(sd.query_devices()):
            if dev["max_input_channels"] > 0:
                result.append((i, dev["name"]))
    except Exception:
        pass
    return result


# ---------------------------------------------------------------------- #
# Entry point
# ---------------------------------------------------------------------- #

def show_settings(config: Config, vocabulary: Vocabulary, hotkeys, dispatch: Callable,
                  on_saved: Callable | None = None) -> None:
    global _dialog_instance
    if _dialog_instance is not None:
        try:
            _dialog_instance.focus()
            return
        except Exception:
            _dialog_instance = None
    _dialog_instance = SettingsDialog(config, vocabulary, hotkeys, dispatch, on_saved)


# ---------------------------------------------------------------------- #
# Small reusable pieces
# ---------------------------------------------------------------------- #

class _Section:
    """A titled block with a consistent left gutter."""

    def __init__(self, parent, title: str | None = None, subtitle: str | None = None):
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.frame.pack(fill="x", pady=(0, 6))
        if title:
            ctk.CTkLabel(self.frame, text=title, font=("", 18, "bold"),
                         anchor="w").pack(fill="x")
        if subtitle:
            ctk.CTkLabel(self.frame, text=subtitle, text_color="gray55",
                         font=("", 12), anchor="w", justify="left",
                         wraplength=430).pack(fill="x", pady=(2, 0))


def _row(parent, label: str | None = None, label_width: int = 150):
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    frame.pack(fill="x", pady=5)
    if label is not None:
        ctk.CTkLabel(frame, text=label, width=label_width, anchor="w"
                     ).pack(side="left")
    return frame


def _hint(parent, text: str, pady=(0, 4)):
    return ctk.CTkLabel(parent, text=text, text_color="gray55", font=("", 11),
                        anchor="w", justify="left", wraplength=430)


class HotkeyField:
    """Press-the-keys recorder. Beats two dropdowns of key names: it shows the
    chord the way the user will actually press it, and can capture keys that
    were never in the list."""

    def __init__(self, parent, hotkeys, dispatch: Callable, names: list[str],
                 on_change: Callable[[list[str]], None] | None = None):
        self._hotkeys = hotkeys
        self._dispatch = dispatch
        self._names = list(names or DEFAULT_DICTATE_HOTKEY)
        self._on_change = on_change
        self._capturing = False

        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.frame.pack(side="left")
        self._display = ctk.CTkLabel(self.frame, text=describe(self._names),
                                     width=180, height=28, corner_radius=6,
                                     fg_color=("gray86", "gray25"))
        self._display.pack(side="left")
        self._btn = ctk.CTkButton(self.frame, text=t("dict.hotkey_change"), width=100,
                                  command=self._start)
        self._btn.pack(side="left", padx=(8, 0))

    def names(self) -> list[str]:
        return list(self._names)

    def _start(self) -> None:
        if self._capturing or self._hotkeys is None:
            return
        self._capturing = True
        self._display.configure(text=t("dict.hotkey_press"))
        self._btn.configure(state="disabled")
        self._hotkeys.start_capture(
            lambda names: self._dispatch(lambda: self._done(names))
        )

    def _done(self, names: list[str]) -> None:
        self._capturing = False
        try:
            # Esc means "never mind" rather than "bind Esc" — Esc is already the
            # app-wide cancel gesture.
            if names and names != ["Esc"]:
                self._names = names
                if self._on_change:
                    self._on_change(self._names)
            self._display.configure(text=describe(self._names))
            self._btn.configure(state="normal", text=t("dict.hotkey_change"))
        except Exception:
            pass  # dialog closed mid-capture


# ---------------------------------------------------------------------- #
# The window
# ---------------------------------------------------------------------- #

class SettingsDialog:
    NAV = [
        ("dictation", "set.nav.dictation"),
        ("vocabulary", "set.nav.vocabulary"),
        ("reading", "set.nav.reading"),
        ("general", "set.nav.general"),
        ("about", "set.nav.about"),
    ]

    def __init__(self, config: Config, vocabulary: Vocabulary, hotkeys,
                 dispatch: Callable, on_saved: Callable | None = None):
        self._config = config
        self._vocab = vocabulary
        self._hotkeys = hotkeys
        self._dispatch = dispatch
        self._on_saved = on_saved

        self._devices: list[tuple[int, str]] = []
        self._test_recording: np.ndarray | None = None
        self._test_rate = 16000
        self._tts_engine = None
        self._tts_previewing = False
        self._pages: dict[str, ctk.CTkScrollableFrame] = {}
        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        self._current = "dictation"

        self._win = ctk.CTkToplevel()
        self._win.title(t("set.title"))
        self._win.geometry("760x600")
        self._win.minsize(700, 520)
        self._win.protocol("WM_DELETE_WINDOW", self._on_cancel)

        self._build()
        self._select("dictation")
        self._win.focus()

    # ------------------------------------------------------------------ #
    # Chrome
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        body = ctk.CTkFrame(self._win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=12, pady=(12, 0))

        sidebar = ctk.CTkFrame(body, width=190)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        for key, label_key in self.NAV:
            indent = 16 if key == "vocabulary" else 0   # visually nested under Dictation
            btn = ctk.CTkButton(
                sidebar, text=t(label_key), anchor="w", height=34,
                corner_radius=6, fg_color="transparent",
                text_color=("gray10", "gray90"),
                hover_color=("gray82", "gray28"),
                command=lambda k=key: self._select(k),
            )
            btn.pack(fill="x", padx=(8 + indent, 8), pady=2)
            self._nav_buttons[key] = btn

        self._content = ctk.CTkFrame(body, fg_color="transparent")
        self._content.pack(side="left", fill="both", expand=True, padx=(12, 0))

        for key, _ in self.NAV:
            page = ctk.CTkScrollableFrame(self._content, fg_color="transparent")
            self._pages[key] = page

        self._build_dictation(self._pages["dictation"])
        self._build_vocabulary(self._pages["vocabulary"])
        self._build_reading(self._pages["reading"])
        self._build_general(self._pages["general"])
        self._build_about(self._pages["about"])

        footer = ctk.CTkFrame(self._win, fg_color="transparent")
        footer.pack(fill="x", padx=12, pady=12)
        ctk.CTkButton(footer, text=t("set.ok"), width=110,
                      command=self._on_ok).pack(side="right")
        ctk.CTkButton(footer, text=t("set.cancel"), width=110, fg_color="gray40",
                      hover_color="gray30", command=self._on_cancel
                      ).pack(side="right", padx=(0, 8))

    def _select(self, key: str) -> None:
        for page in self._pages.values():
            page.pack_forget()
        self._pages[key].pack(fill="both", expand=True)
        for k, btn in self._nav_buttons.items():
            selected = k == key
            btn.configure(fg_color=("gray78", "gray30") if selected else "transparent")
        self._current = key

    # ------------------------------------------------------------------ #
    # Page: Dictation
    # ------------------------------------------------------------------ #

    def _build_dictation(self, page) -> None:
        _Section(page, t("dict.head"), t("dict.sub"))

        row = _row(page, t("dict.hotkey"))
        self._hotkey_field = HotkeyField(row, self._hotkeys, self._dispatch,
                                         self._config.get("hotkey_dictate"))
        _hint(page, t("hk.cancel_hint")).pack(fill="x", padx=150, pady=(0, 6))

        row = _row(page, t("dict.mode"))
        self._mode_var = ctk.StringVar(
            value=t("dict.mode.hold") if self._config.get("dictation_mode") == "hold"
            else t("dict.mode.toggle"))
        ctk.CTkSegmentedButton(
            row, values=[t("dict.mode.hold"), t("dict.mode.toggle")],
            variable=self._mode_var, command=lambda _v: self._sync_mode_hint(),
        ).pack(side="left")
        self._mode_hint = _hint(page, "")
        self._mode_hint.pack(fill="x", padx=150, pady=(0, 10))
        self._sync_mode_hint()

        # ── recognition engine ──────────────────────────────────────────
        row = _row(page, t("dict.engine"))
        self._engine_var = ctk.StringVar(
            value=t("dict.engine.offline") if self._config.get("provider") == "local"
            else t("dict.engine.online"))
        ctk.CTkSegmentedButton(
            row, values=[t("dict.engine.online"), t("dict.engine.offline")],
            variable=self._engine_var, command=lambda _v: self._sync_engine(),
        ).pack(side="left")
        self._engine_hint = _hint(page, "")
        self._engine_hint.pack(fill="x", padx=150, pady=(0, 6))

        self._online_panel = ctk.CTkFrame(page, fg_color="transparent")
        self._offline_panel = ctk.CTkFrame(page, fg_color="transparent")
        self._build_online_panel(self._online_panel)
        self._build_offline_panel(self._offline_panel)

        self._tail = ctk.CTkFrame(page, fg_color="transparent")
        self._tail.pack(fill="x")

        row = _row(self._tail, t("dict.language"))
        self._speech_lang_var = ctk.StringVar(value=self._speech_label(
            self._config.get("language") or ""))
        ctk.CTkOptionMenu(row, variable=self._speech_lang_var,
                          values=[self._speech_label(c) for c, _ in SPEECH_LANGUAGES],
                          width=250, command=lambda _v: self._sync_language_hint()
                          ).pack(side="left")
        self._language_hint = _hint(self._tail, "")
        self._language_hint.pack(fill="x", padx=150)
        self._sync_language_hint()

        row = _row(self._tail, "")
        self._autopaste = ctk.CTkSwitch(row, text=t("dict.autopaste"))
        self._autopaste.select() if self._config.get("autopaste") else self._autopaste.deselect()
        self._autopaste.pack(side="left")
        _hint(self._tail, t("dict.autopaste_hint")).pack(fill="x", padx=150)

        self._sync_engine()

    @staticmethod
    def _speech_label(code: str) -> str:
        for c, label in SPEECH_LANGUAGES:
            if c == code:
                return t(label) if label.startswith("dict.") else label
        return code

    @staticmethod
    def _speech_code(label: str) -> str:
        for c, lbl in SPEECH_LANGUAGES:
            text = t(lbl) if lbl.startswith("dict.") else lbl
            if text == label:
                return c
        return ""

    def _sync_language_hint(self) -> None:
        layout_mode = self._speech_code(self._speech_lang_var.get()) == "layout"
        self._language_hint.configure(
            text=t("dict.language.layout_hint") if layout_mode else "")

    def _sync_mode_hint(self) -> None:
        hold = self._mode_var.get() == t("dict.mode.hold")
        self._mode_hint.configure(
            text=t("dict.mode.hold_hint") if hold else t("dict.mode.toggle_hint"))

    def _sync_engine(self) -> None:
        online = self._engine_var.get() == t("dict.engine.online")
        self._engine_hint.configure(
            text=t("dict.engine.online_hint") if online else t("dict.engine.offline_hint"))
        self._online_panel.pack_forget()
        self._offline_panel.pack_forget()
        self._tail.pack_forget()
        (self._online_panel if online else self._offline_panel).pack(fill="x")
        self._tail.pack(fill="x", pady=(8, 0))

    def _build_online_panel(self, panel) -> None:
        row = _row(panel, t("dict.service"))
        self._service_var = ctk.StringVar(
            value="Groq" if self._config.get("provider") == "groq" else "Gemini")
        ctk.CTkSegmentedButton(row, values=["Gemini", "Groq"],
                               variable=self._service_var,
                               command=lambda _v: self._sync_service()).pack(side="left")

        row = _row(panel, t("dict.key"))
        self._key_entry = ctk.CTkEntry(row, show="•", width=250)
        self._key_entry.pack(side="left")
        ctk.CTkButton(row, text="👁", width=34,
                      command=self._toggle_key_visibility).pack(side="left", padx=(6, 0))

        self._key_link = ctk.CTkButton(
            panel, text=t("dict.key_get"), height=24, width=140,
            fg_color="transparent", text_color=("#1f6aa5", "#6aa9e9"),
            hover_color=("gray88", "gray26"), anchor="w",
            command=lambda: _open_url(
                "https://aistudio.google.com/apikey"
                if self._service_var.get() == "Gemini" else "https://console.groq.com/keys"),
        )
        self._key_link.pack(anchor="w", padx=146)

        # Keys are kept per service so switching back and forth never loses one.
        self._keys = {
            "Gemini": self._config.get("gemini_api_key") or "",
            "Groq": self._config.get("groq_api_key") or "",
        }
        self._key_shown_for = self._service_var.get()
        self._key_entry.insert(0, self._keys[self._key_shown_for])

    def _sync_service(self) -> None:
        self._keys[self._key_shown_for] = self._key_entry.get().strip()
        self._key_shown_for = self._service_var.get()
        self._key_entry.delete(0, "end")
        self._key_entry.insert(0, self._keys[self._key_shown_for])

    def _toggle_key_visibility(self) -> None:
        self._key_entry.configure(show="" if self._key_entry.cget("show") else "•")

    def _build_offline_panel(self, panel) -> None:
        self._cached_names = _scan_cached_models(LOCAL_MODELS)
        model = self._config.get("local_model")

        row = _row(panel, t("dict.quality"))
        quality_values = [t("dict.quality.fast"), t("dict.quality.balanced"),
                          t("dict.quality.best"), t("set.advanced")]
        preset = MODEL_QUALITY.get(model)
        self._quality_var = ctk.StringVar(
            value=t(f"dict.quality.{preset}") if preset else t("set.advanced"))
        ctk.CTkSegmentedButton(row, values=quality_values, variable=self._quality_var,
                               command=lambda _v: self._sync_quality()).pack(side="left")

        self._advanced = ctk.CTkFrame(panel, fg_color="transparent")

        row = _row(self._advanced, t("dict.model"))
        self._local_model_var = ctk.StringVar(value=model)
        ctk.CTkOptionMenu(row, variable=self._local_model_var, values=LOCAL_MODELS,
                          width=220, command=self._on_model_change).pack(side="left")

        row = _row(self._advanced, t("dict.device"))
        self._local_device_var = ctk.StringVar(value=self._config.get("local_device"))
        ctk.CTkOptionMenu(row, variable=self._local_device_var,
                          values=LOCAL_DEVICES, width=140).pack(side="left")

        row = _row(self._advanced, t("dict.compute"))
        self._local_compute_var = ctk.StringVar(value=self._config.get("local_compute_type"))
        ctk.CTkOptionMenu(row, variable=self._local_compute_var,
                          values=LOCAL_COMPUTE, width=180).pack(side="left")

        self._punct_row = _row(panel, "")
        self._punctuate = ctk.CTkSwitch(self._punct_row, text=t("dict.punctuate"))
        self._punctuate.select() if self._config.get("punctuate") else self._punctuate.deselect()
        self._punctuate.pack(side="left")

        row = _row(panel, "")
        self._download_btn = ctk.CTkButton(row, text=t("dict.download"), width=200,
                                           command=self._on_download)
        self._download_btn.pack(side="left")
        self._download_bar = ctk.CTkProgressBar(panel, height=6)
        self._download_bar.set(0)
        self._download_status = _hint(panel, "")
        self._download_status.pack(fill="x", padx=150, pady=(2, 0))

        self._sync_quality()
        self._on_model_change(self._local_model_var.get())

    def _sync_quality(self) -> None:
        """The three presets are the whole story for most people; the exact
        model / device / precision knobs only appear if you ask for them."""
        choice = self._quality_var.get()
        advanced = choice == t("set.advanced")
        if not advanced:
            for key, model in QUALITY_MODELS.items():
                if choice == t(f"dict.quality.{key}"):
                    self._local_model_var.set(model)
                    self._on_model_change(model)
                    break
        self._advanced.pack_forget()
        if advanced:
            self._advanced.pack(fill="x", before=self._punct_row)

    def _on_model_change(self, name: str) -> None:
        if not hasattr(self, "_download_status"):
            return
        if name in self._cached_names:
            self._download_status.configure(text="✓ " + t("dict.dl_ready", name=name),
                                            text_color="#4caf50")
            self._download_btn.configure(text=t("dict.redownload"))
        else:
            self._download_status.configure(text=t("dict.dl_missing", name=name),
                                            text_color="gray55")
            self._download_btn.configure(text=t("dict.download"))

    def _on_download(self) -> None:
        name = self._local_model_var.get()
        self._download_btn.configure(state="disabled", text=t("dict.downloading"))
        self._download_status.configure(text=t("dict.dl_progress", name=name),
                                        text_color="gray55")
        self._download_bar.pack(fill="x", padx=150, pady=(6, 0))
        self._download_bar.configure(mode="indeterminate")
        self._download_bar.start()
        threading.Thread(target=self._download_worker, args=(name,), daemon=True).start()

    def _download_worker(self, name: str) -> None:
        try:
            _download_local_model(name)
            self._dispatch(lambda: self._on_download_done(name, None))
        except Exception as e:
            self._dispatch(lambda: self._on_download_done(name, str(e)))

    def _on_download_done(self, name: str, err: str | None) -> None:
        try:
            self._download_bar.stop()
            self._download_bar.pack_forget()
            self._download_btn.configure(state="normal")
            if err:
                self._download_status.configure(text=f"⚠ {err}", text_color="#d9534f")
                self._download_btn.configure(text=t("dict.download"))
            else:
                self._cached_names.add(name)
                self._on_model_change(name)
        except Exception:
            pass  # dialog closed

    # ------------------------------------------------------------------ #
    # Page: Vocabulary
    # ------------------------------------------------------------------ #

    def _build_vocabulary(self, page) -> None:
        _Section(page, t("voc.head"), t("voc.sub"))

        ctk.CTkLabel(page, text=t("voc.terms"), anchor="w",
                     font=("", 13, "bold")).pack(fill="x", pady=(10, 0))
        _hint(page, t("voc.terms_hint")).pack(fill="x")
        self._terms_box = ctk.CTkTextbox(page, height=140)
        self._terms_box.pack(fill="x", pady=(4, 0))
        self._terms_box.insert("1.0", self._vocab.terms_text())

        ctk.CTkLabel(page, text=t("voc.corrections"), anchor="w",
                     font=("", 13, "bold")).pack(fill="x", pady=(16, 0))
        _hint(page, t("voc.corr_hint")).pack(fill="x")
        self._corr_box = ctk.CTkTextbox(page, height=140)
        self._corr_box.pack(fill="x", pady=(4, 0))
        self._corr_box.insert("1.0", self._vocab.corrections_text())

    # ------------------------------------------------------------------ #
    # Page: Reading
    # ------------------------------------------------------------------ #

    def _build_reading(self, page) -> None:
        _Section(page, t("read.head"), t("read.sub"))

        row = _row(page, t("read.trigger"))
        self._read_trigger_var = ctk.StringVar(
            value=t("read.trigger.custom")
            if self._config.get("read_trigger") == "custom"
            else t("read.trigger.gesture"))
        ctk.CTkOptionMenu(row, variable=self._read_trigger_var, width=290,
                          values=[t("read.trigger.gesture"), t("read.trigger.custom")],
                          command=lambda _v: self._sync_read_trigger()).pack(side="left")

        self._read_key_row = ctk.CTkFrame(page, fg_color="transparent")
        inner = _row(self._read_key_row, t("dict.hotkey"))
        self._read_hotkey_field = HotkeyField(inner, self._hotkeys, self._dispatch,
                                              self._config.get("hotkey_read"))

        row = self._read_engine_row = _row(page, t("read.voice_engine"))
        self._tts_engine_var = ctk.StringVar(
            value=t("read.engine.online") if self._config.get("tts_engine") == "edge"
            else t("read.engine.offline"))
        ctk.CTkSegmentedButton(
            row, values=[t("read.engine.online"), t("read.engine.offline")],
            variable=self._tts_engine_var, command=lambda _v: self._sync_tts_engine(),
        ).pack(side="left")
        self._tts_engine_hint = _hint(page, "")
        self._tts_engine_hint.pack(fill="x", padx=150, pady=(0, 6))

        self._edge_panel = ctk.CTkFrame(page, fg_color="transparent")
        self._piper_panel = ctk.CTkFrame(page, fg_color="transparent")
        self._build_edge_panel(self._edge_panel)
        self._build_piper_panel(self._piper_panel)

        self._preview_row = ctk.CTkFrame(page, fg_color="transparent")
        self._preview_row.pack(fill="x", pady=(14, 0))
        self._preview_btn = ctk.CTkButton(self._preview_row, text="▶  " + t("read.test"),
                                          width=170, command=self._on_preview)
        self._preview_btn.pack(anchor="w")
        self._preview_status = _hint(self._preview_row, "")
        self._preview_status.pack(fill="x", pady=(4, 0))

        self._sync_read_trigger()
        self._sync_tts_engine()

    def _sync_read_trigger(self) -> None:
        self._read_key_row.pack_forget()
        if self._read_trigger_var.get() == t("read.trigger.custom"):
            self._read_key_row.pack(fill="x", before=self._read_engine_row)

    def _build_edge_panel(self, panel) -> None:
        row = _row(panel, t("read.voice"))
        self._tts_voice_var = ctk.StringVar(value=self._config.get("tts_voice"))
        ctk.CTkComboBox(row, variable=self._tts_voice_var, values=EDGE_VOICES,
                        width=290).pack(side="left")

        for label, key, values in (
            (t("read.speed"), "tts_rate", TTS_RATES),
            (t("read.volume"), "tts_volume", TTS_VOLUMES),
            (t("read.pitch"), "tts_pitch", TTS_PITCHES),
        ):
            row = _row(panel, label)
            var = ctk.StringVar(value=self._config.get(key))
            setattr(self, f"_{key}_var", var)
            ctk.CTkOptionMenu(row, variable=var, values=values, width=120).pack(side="left")

    def _build_piper_panel(self, panel) -> None:
        row = _row(panel, t("read.voice_ru"))
        self._piper_voice_var = ctk.StringVar(value=self._config.get("tts_piper_voice"))
        ctk.CTkOptionMenu(row, variable=self._piper_voice_var, values=PIPER_RU_VOICES,
                          width=240, command=lambda _v: self._refresh_piper_status()
                          ).pack(side="left")

        row = _row(panel, t("read.voice_en"))
        self._piper_voice_en_var = ctk.StringVar(value=self._config.get("tts_piper_voice_en"))
        ctk.CTkOptionMenu(row, variable=self._piper_voice_en_var, values=PIPER_EN_VOICES,
                          width=240, command=lambda _v: self._refresh_piper_status()
                          ).pack(side="left")

        row = _row(panel, "")
        self._piper_route = ctk.CTkSwitch(row, text=t("read.route_en"))
        self._piper_route.select() if self._config.get("tts_piper_route_en") else self._piper_route.deselect()
        self._piper_route.pack(side="left")

        row = _row(panel, "")
        self._piper_accent = ctk.CTkSwitch(row, text=t("read.accent"))
        self._piper_accent.select() if self._config.get("tts_piper_accent") else self._piper_accent.deselect()
        self._piper_accent.pack(side="left")

        row = _row(panel, "")
        self._piper_dl_btn = ctk.CTkButton(row, text=t("read.download"), width=200,
                                           command=self._on_piper_download)
        self._piper_dl_btn.pack(side="left")
        self._piper_bar = ctk.CTkProgressBar(panel, height=6)
        self._piper_bar.set(0)
        self._piper_status = _hint(panel, "")
        self._piper_status.pack(fill="x", padx=150, pady=(2, 0))
        _hint(panel, t("read.size_hint")).pack(fill="x", padx=150, pady=(4, 0))

        self._refresh_piper_status()

    def _sync_tts_engine(self) -> None:
        online = self._tts_engine_var.get() == t("read.engine.online")
        self._tts_engine_hint.configure(
            text=t("read.engine.online_hint") if online else t("read.engine.offline_hint"))
        self._edge_panel.pack_forget()
        self._piper_panel.pack_forget()
        self._preview_row.pack_forget()
        (self._edge_panel if online else self._piper_panel).pack(fill="x")
        self._preview_row.pack(fill="x", pady=(14, 0))

    def _refresh_piper_status(self) -> None:
        missing = [n for n in (self._piper_voice_var.get(), self._piper_voice_en_var.get())
                   if not _piper_cached(n)]
        if missing:
            self._piper_status.configure(text=t("read.voices_missing", names=", ".join(missing)),
                                         text_color="gray55")
            self._piper_dl_btn.configure(text=t("read.download"))
        else:
            self._piper_status.configure(text="✓ " + t("read.voices_ready"),
                                         text_color="#4caf50")
            self._piper_dl_btn.configure(text=t("read.redownload"))

    def _on_piper_download(self) -> None:
        ru = self._piper_voice_var.get()
        en = self._piper_voice_en_var.get()
        accent = bool(self._piper_accent.get())
        self._piper_dl_btn.configure(state="disabled", text=t("dict.downloading"))
        self._piper_bar.pack(fill="x", padx=150, pady=(6, 0))
        self._piper_bar.configure(mode="indeterminate")
        self._piper_bar.start()
        threading.Thread(target=self._piper_dl_worker, args=(ru, en, accent),
                         daemon=True).start()

    def _piper_dl_worker(self, ru: str, en: str, accent: bool) -> None:
        err = None
        try:
            for name in {ru, en}:
                _download_piper_voice(name)
            if accent:
                import tts
                if tts.get_accentizer() is None:
                    err = "stress model failed to load (voices OK)"
        except Exception as e:
            err = str(e)
        self._dispatch(lambda: self._on_piper_dl_done(err))

    def _on_piper_dl_done(self, err: str | None) -> None:
        try:
            self._piper_bar.stop()
            self._piper_bar.pack_forget()
            self._piper_dl_btn.configure(state="normal")
            if err:
                self._piper_status.configure(text=f"⚠ {err}", text_color="#d9534f")
            else:
                self._refresh_piper_status()
        except Exception:
            pass

    # ── voice preview ─────────────────────────────────────────────────
    def _current_tts_spec(self) -> dict:
        return {
            "engine": "edge" if self._tts_engine_var.get() == t("read.engine.online") else "piper",
            "voice": self._tts_voice_var.get().strip(),
            "rate": self._tts_rate_var.get(),
            "volume": self._tts_volume_var.get(),
            "pitch": self._tts_pitch_var.get(),
            "piper_voice": self._piper_voice_var.get(),
            "piper_voice_en": self._piper_voice_en_var.get(),
            "piper_route_en": bool(self._piper_route.get()),
            "piper_accent": bool(self._piper_accent.get()),
        }

    def _on_preview(self) -> None:
        if self._tts_previewing:
            self._stop_preview()
            return
        try:
            from tts import TTSEngine
            if self._tts_engine is None:
                self._tts_engine = TTSEngine(self._config)
            spec = self._current_tts_spec()
            ok, err = self._tts_engine.is_available(spec["engine"])
            if not ok:
                self._preview_status.configure(text=f"⚠ {err}", text_color="#d9534f")
                return
            self._tts_previewing = True
            self._preview_btn.configure(text="■  " + t("read.stop"))
            self._preview_status.configure(text=t("read.speaking"), text_color="gray55")
            self._tts_engine.speak_with_spec(
                TTS_PREVIEW_TEXT, spec,
                on_done=lambda: self._dispatch(self._on_preview_done),
            )
        except Exception as e:
            self._tts_previewing = False
            self._preview_btn.configure(text="▶  " + t("read.test"))
            self._preview_status.configure(text=f"⚠ {e}", text_color="#d9534f")

    def _stop_preview(self) -> None:
        if self._tts_engine is not None:
            try:
                self._tts_engine.stop()
            except Exception:
                pass
        self._on_preview_done()

    def _on_preview_done(self) -> None:
        self._tts_previewing = False
        try:
            self._preview_btn.configure(text="▶  " + t("read.test"))
            self._preview_status.configure(text="")
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # Page: General
    # ------------------------------------------------------------------ #

    def _build_general(self, page) -> None:
        _Section(page, t("gen.head"))

        self._devices = _query_devices()
        names = [n for _, n in self._devices] or ["—"]
        saved = self._config.get("audio_device")
        initial = names[0]
        if isinstance(saved, int):
            for idx, name in self._devices:
                if idx == saved:
                    initial = name
                    break

        row = _row(page, t("gen.mic"))
        self._device_var = ctk.StringVar(value=initial)
        self._device_menu = ctk.CTkOptionMenu(row, variable=self._device_var,
                                              values=names, width=270)
        self._device_menu.pack(side="left")
        ctk.CTkButton(row, text="↺", width=34,
                      command=self._refresh_devices).pack(side="left", padx=(6, 0))

        row = _row(page, "")
        self._test_btn = ctk.CTkButton(row, text=t("gen.mic_test"), width=140,
                                       command=self._on_test_mic)
        self._test_btn.pack(side="left")
        self._test_status = _hint(page, "")
        self._test_status.pack(fill="x", padx=150, pady=(2, 6))

        row = _row(page, t("gen.sample_rate"))
        self._sample_rate_var = ctk.StringVar(value=str(self._config.get("audio_sample_rate")))
        ctk.CTkOptionMenu(row, variable=self._sample_rate_var, values=SAMPLE_RATES,
                          width=140).pack(side="left")

        row = _row(page, t("gen.ui_language"))
        self._ui_lang_var = ctk.StringVar(
            value=LANGUAGE_NAMES.get(self._config.get("ui_language"), "Русский"))
        ctk.CTkOptionMenu(row, variable=self._ui_lang_var,
                          values=[LANGUAGE_NAMES[l] for l in LANGUAGES],
                          width=180).pack(side="left")
        _hint(page, t("gen.restart_hint")).pack(fill="x", padx=150)

        row = _row(page, t("gen.theme"))
        self._theme_labels = {t("gen.theme.system"): "system",
                              t("gen.theme.light"): "light",
                              t("gen.theme.dark"): "dark"}
        current_theme = self._config.get("theme")
        self._theme_var = ctk.StringVar(
            value=next((k for k, v in self._theme_labels.items() if v == current_theme),
                       t("gen.theme.system")))
        ctk.CTkOptionMenu(row, variable=self._theme_var,
                          values=list(self._theme_labels), width=180,
                          command=self._on_theme_change).pack(side="left")

        self._switches: dict[str, ctk.CTkSwitch] = {}
        for key, label, value in (
            ("autostart", t("gen.autostart"), autostart.is_enabled()),
            ("play_sounds", t("gen.sounds"), self._config.get("play_sounds")),
            ("show_notifications", t("gen.notifications"), self._config.get("show_notifications")),
            ("show_hud", t("gen.hud"), self._config.get("show_hud")),
            ("keep_history", t("gen.history"), self._config.get("keep_history")),
        ):
            row = _row(page, "")
            sw = ctk.CTkSwitch(row, text=label)
            sw.select() if value else sw.deselect()
            sw.pack(side="left")
            self._switches[key] = sw

    def _on_theme_change(self, label: str) -> None:
        ctk.set_appearance_mode(self._theme_labels.get(label, "system"))

    def _refresh_devices(self) -> None:
        self._devices = _query_devices()
        names = [n for _, n in self._devices] or ["—"]
        self._device_menu.configure(values=names)
        if self._device_var.get() not in names:
            self._device_var.set(names[0])

    def _selected_device_index(self) -> int | None:
        for idx, name in self._devices:
            if name == self._device_var.get():
                return idx
        return None

    def _on_test_mic(self) -> None:
        self._test_btn.configure(state="disabled", text=t("gen.mic_testing"))
        self._test_status.configure(text="")
        device = self._selected_device_index()
        try:
            rate = int(self._sample_rate_var.get())
        except ValueError:
            rate = 16000

        def run():
            try:
                data = sd.rec(int(2 * rate), samplerate=rate, channels=1,
                              dtype="int16", device=device)
                sd.wait()
                self._dispatch(lambda: self._on_test_done(data, rate))
            except Exception as e:
                self._dispatch(lambda: self._on_test_error(str(e)))

        threading.Thread(target=run, daemon=True).start()

    def _on_test_done(self, data: np.ndarray, rate: int) -> None:
        self._test_recording = data
        self._test_rate = rate
        self._test_btn.configure(state="normal", text="▶  " + t("gen.mic_play"),
                                 command=self._play_test)
        self._test_status.configure(text=t("gen.mic_ok"), text_color="gray55")

    def _on_test_error(self, msg: str) -> None:
        self._test_btn.configure(state="normal", text=t("gen.mic_test"))
        self._test_status.configure(text=f"⚠ {msg}", text_color="#d9534f")

    def _play_test(self) -> None:
        if self._test_recording is None:
            return
        sd.play(self._test_recording.flatten(), self._test_rate)
        self._test_btn.configure(text=t("gen.mic_test"), command=self._on_test_mic)
        self._test_status.configure(text="")

    # ------------------------------------------------------------------ #
    # Page: About
    # ------------------------------------------------------------------ #

    def _build_about(self, page) -> None:
        _Section(page, t("about.head"))

        ctk.CTkLabel(page, text=f"{t('about.version')} {APP_VERSION}", anchor="w"
                     ).pack(fill="x", pady=(6, 12))

        ctk.CTkLabel(page, text=t("about.hotkeys"), anchor="w",
                     font=("", 13, "bold")).pack(fill="x")
        cheat = ctk.CTkFrame(page)
        cheat.pack(fill="x", pady=(4, 14))
        keys = describe(self._config.get("hotkey_dictate"))
        for left, right in (
            (t("tray.dictate"), f"{keys} — {t('hk.hold')}"),
            (t("tray.read"), f"{keys} ×2 — {t('hk.double_tap')}"),
            (t("set.cancel"), "Esc"),
        ):
            line = ctk.CTkFrame(cheat, fg_color="transparent")
            line.pack(fill="x", padx=12, pady=4)
            ctk.CTkLabel(line, text=left, width=150, anchor="w").pack(side="left")
            ctk.CTkLabel(line, text=right, anchor="w",
                         text_color="gray55").pack(side="left")

        self._disk_label = ctk.CTkLabel(page, text=t("about.calc"), anchor="w",
                                        text_color="gray55")
        self._disk_label.pack(fill="x", pady=(0, 6))
        threading.Thread(target=self._calc_disk, daemon=True).start()

        ctk.CTkButton(page, text=t("about.models_open"), width=250, anchor="w",
                      fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"),
                      command=lambda: _open_folder(_piper_dir())).pack(anchor="w", pady=3)
        ctk.CTkButton(page, text=t("about.logs"), width=250, anchor="w",
                      fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"),
                      command=lambda: _open_folder(CONFIG_PATH.parent)).pack(anchor="w", pady=3)
        ctk.CTkButton(page, text=t("about.rerun_setup"), width=250, anchor="w",
                      fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"),
                      command=self._rerun_setup).pack(anchor="w", pady=3)
        self._rerun_hint = _hint(page, "")
        self._rerun_hint.pack(fill="x", pady=(4, 0))

    def _rerun_setup(self) -> None:
        """Clear the first-run flag so the wizard opens again. Deliberately does
        not launch it from here: the settings window would sit behind it, and
        both would be editing the same config."""
        self._config.set("first_run_done", False)
        self._rerun_hint.configure(text=t("about.rerun_done"), text_color="#4caf50")

    def _calc_disk(self) -> None:
        size = _models_disk_usage()
        self._dispatch(lambda: self._show_disk(size))

    def _show_disk(self, size: str) -> None:
        try:
            self._disk_label.configure(text=t("about.models", size=size))
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # Save / close
    # ------------------------------------------------------------------ #

    def _on_ok(self) -> None:
        self._save()
        self._close()
        if self._on_saved:
            self._on_saved()

    def _on_cancel(self) -> None:
        # Theme is applied live for preview; put it back if the user bails out.
        ctk.set_appearance_mode(self._config.get("theme"))
        self._close()

    def _save(self) -> None:
        online = self._engine_var.get() == t("dict.engine.online")
        self._keys[self._key_shown_for] = self._key_entry.get().strip()
        if online:
            provider = "groq" if self._service_var.get() == "Groq" else "gemini"
        else:
            provider = "local"

        values = {
            "hotkey_dictate": self._hotkey_field.names(),
            "dictation_mode": "hold" if self._mode_var.get() == t("dict.mode.hold") else "toggle",
            "provider": provider,
            "gemini_api_key": self._keys["Gemini"],
            "groq_api_key": self._keys["Groq"],
            "local_model": self._local_model_var.get(),
            "local_device": self._local_device_var.get(),
            "local_compute_type": self._local_compute_var.get(),
            "punctuate": bool(self._punctuate.get()),
            "language": self._speech_code(self._speech_lang_var.get()),
            "autopaste": bool(self._autopaste.get()),
            "read_trigger": ("custom"
                             if self._read_trigger_var.get() == t("read.trigger.custom")
                             else "double_tap"),
            "hotkey_read": self._read_hotkey_field.names(),
            "tts_engine": "edge" if self._tts_engine_var.get() == t("read.engine.online") else "piper",
            "tts_voice": self._tts_voice_var.get().strip(),
            "tts_rate": self._tts_rate_var.get(),
            "tts_volume": self._tts_volume_var.get(),
            "tts_pitch": self._tts_pitch_var.get(),
            "tts_piper_voice": self._piper_voice_var.get(),
            "tts_piper_voice_en": self._piper_voice_en_var.get(),
            "tts_piper_route_en": bool(self._piper_route.get()),
            "tts_piper_accent": bool(self._piper_accent.get()),
            "audio_device": self._selected_device_index(),
            "ui_language": next(
                (code for code, name in LANGUAGE_NAMES.items()
                 if name == self._ui_lang_var.get()), "ru"),
            "theme": self._theme_labels.get(self._theme_var.get(), "system"),
        }
        try:
            values["audio_sample_rate"] = int(self._sample_rate_var.get())
        except ValueError:
            pass
        for key in ("play_sounds", "show_notifications", "show_hud", "keep_history"):
            values[key] = bool(self._switches[key].get())

        self._config.update(values)
        autostart.set_enabled(bool(self._switches["autostart"].get()))
        self._vocab.set_from_text(self._terms_box.get("1.0", "end"),
                                  self._corr_box.get("1.0", "end"))
        logger.info("Settings saved (provider=%s)", provider)

    def focus(self) -> None:
        self._win.lift()
        self._win.focus_force()

    def _close(self) -> None:
        global _dialog_instance
        _dialog_instance = None
        if self._hotkeys is not None:
            self._hotkeys.cancel_capture()
        if self._tts_engine is not None:
            try:
                self._tts_engine.stop()
            except Exception:
                pass
        try:
            self._win.destroy()
        except Exception:
            pass
