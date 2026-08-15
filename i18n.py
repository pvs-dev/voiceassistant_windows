"""UI localisation (ru / en).

One flat table, `key: (ru, en)`. `t("key")` returns the string for the language
currently selected in Settings → General. `set_language()` is called once at
startup and again whenever the user switches; widgets are rebuilt rather than
re-labelled, so no observer machinery is needed.
"""

LANGUAGES = ["ru", "en"]
LANGUAGE_NAMES = {"ru": "Русский", "en": "English"}

_lang = "ru"

STRINGS: dict[str, tuple[str, str]] = {
    # ── app / states ────────────────────────────────────────────────── #
    "app.name":            ("Voice Assistant", "Voice Assistant"),
    "state.idle":          ("Готов", "Ready"),
    "state.recording":     ("Запись…", "Recording…"),
    "state.transcribing":  ("Распознаю…", "Transcribing…"),
    "state.speaking":      ("Читаю вслух…", "Speaking…"),
    "state.paused":        ("Приостановлено", "Paused"),

    # ── tray menu ───────────────────────────────────────────────────── #
    "tray.dictate":        ("Диктовка", "Dictate"),
    "tray.read":           ("Читать вслух", "Read aloud"),
    "tray.history":        ("История диктовок…", "Dictation history…"),
    "tray.fix_last":       ("Исправить последнюю фразу…", "Fix last phrase…"),
    "tray.pause":          ("Приостановить", "Pause"),
    "tray.resume":         ("Возобновить", "Resume"),
    "tray.settings":       ("Настройки…", "Settings…"),
    "tray.quit":           ("Выход", "Quit"),

    # ── hotkey descriptions ─────────────────────────────────────────── #
    "hk.hold":             ("удерживать", "hold"),
    "hk.double_tap":       ("двойное нажатие", "double-tap"),
    "hk.cancel_hint":      ("Esc — отменить запись", "Esc — cancel recording"),

    # ── notifications ───────────────────────────────────────────────── #
    "notify.no_key.title": ("Нужен ключ API", "API key required"),
    "notify.no_key.body":  ("Откройте Настройки → Диктовка и вставьте ключ,\n"
                            "или переключитесь на офлайн-распознавание.",
                            "Open Settings → Dictation and paste a key,\n"
                            "or switch to offline recognition."),
    "notify.error.title":  ("Ошибка распознавания", "Transcription error"),
    "notify.mic.title":    ("Ошибка микрофона", "Microphone error"),
    "notify.tts.title":    ("Чтение вслух", "Read aloud"),
    "notify.tts.empty":    ("Сначала выделите текст, потом повторите жест.",
                            "Select some text first, then repeat the gesture."),
    "notify.tts.error":    ("Ошибка озвучки", "Read-aloud error"),
    "notify.paste_failed.title": ("Готово — вставьте вручную",
                                  "Done — paste manually"),
    "notify.paste_failed.body":  ("Текст в буфере обмена (Ctrl+V)",
                                  "Text is in the clipboard (Ctrl+V)"),
    "notify.nothing_yet":  ("Пока нечего исправлять", "Nothing transcribed yet"),
    "notify.cancelled":    ("Запись отменена", "Recording cancelled"),
    "notify.already_running": ("Voice Assistant уже запущен — ищите значок\n"
                               "в системном трее, рядом с часами.",
                               "Voice Assistant is already running — look for its\n"
                               "icon in the system tray, next to the clock."),

    # ── HUD ─────────────────────────────────────────────────────────── #
    "hud.recording":       ("Запись", "Recording"),
    "hud.transcribing":    ("Распознаю…", "Transcribing…"),
    "hud.speaking":        ("Читаю вслух…", "Speaking…"),
    "hud.cancel":          ("Esc — отмена", "Esc to cancel"),

    # ── settings: chrome ────────────────────────────────────────────── #
    "set.title":           ("Voice Assistant — Настройки", "Voice Assistant — Settings"),
    "set.ok":              ("Готово", "Done"),
    "set.cancel":          ("Отмена", "Cancel"),
    "set.nav.dictation":   ("Диктовка", "Dictation"),
    "set.nav.vocabulary":  ("Словарь", "Vocabulary"),
    "set.nav.reading":     ("Чтение вслух", "Read aloud"),
    "set.nav.general":     ("Общее", "General"),
    "set.nav.about":       ("О программе", "About"),
    "set.advanced":        ("Дополнительно", "Advanced"),

    # ── settings: dictation ─────────────────────────────────────────── #
    "dict.head":           ("Диктовка", "Dictation"),
    "dict.sub":            ("Наговорите текст — он появится в активном окне.",
                            "Speak, and the text lands in the active window."),
    "dict.hotkey":         ("Клавиша", "Key"),
    "dict.hotkey_change":  ("Изменить…", "Change…"),
    "dict.hotkey_press":   ("Нажмите клавиши…", "Press keys…"),
    "dict.mode":           ("Режим", "Mode"),
    "dict.mode.hold":      ("Удерживать", "Hold"),
    "dict.mode.toggle":    ("Переключать", "Toggle"),
    "dict.mode.hold_hint": ("Держите клавишу, пока говорите.",
                            "Hold the key while you speak."),
    "dict.mode.toggle_hint": ("Нажали — говорите — нажали ещё раз.",
                              "Press once to start, press again to finish."),
    "dict.engine":         ("Распознавание", "Recognition"),
    "dict.engine.online":  ("Онлайн", "Online"),
    "dict.engine.offline": ("Офлайн", "Offline"),
    "dict.engine.online_hint":  ("Быстро и точно, нужен интернет и ключ API.",
                                 "Fast and accurate; needs internet and an API key."),
    "dict.engine.offline_hint": ("Работает без интернета, ничего не уходит наружу.",
                                 "Works with no internet; nothing leaves your PC."),
    "dict.service":        ("Сервис", "Service"),
    "dict.key":            ("Ключ API", "API key"),
    "dict.key_get":        ("Получить ключ", "Get a key"),
    "dict.quality":        ("Качество", "Quality"),
    "dict.quality.fast":   ("Быстро", "Fast"),
    "dict.quality.balanced": ("Сбалансированно", "Balanced"),
    "dict.quality.best":   ("Максимум", "Best"),
    "dict.language":       ("Язык речи", "Speech language"),
    "dict.language.auto":  ("Определять автоматически", "Detect automatically"),
    "dict.language.layout": ("По раскладке клавиатуры", "Follow the keyboard layout"),
    "dict.language.layout_hint": (
        "Язык берётся из раскладки того окна, куда вы диктуете. Переключили\n"
        "раскладку — переключился и язык распознавания.",
        "Taken from the layout of the window you dictate into. Switch the\n"
        "layout and the recognition language follows."),
    "dict.punctuate":      ("Расставлять знаки препинания", "Restore punctuation"),
    "dict.autopaste":      ("Вставлять текст сразу", "Paste text automatically"),
    "dict.autopaste_hint": ("Если выключить — текст только копируется в буфер.",
                            "When off, the text is only copied to the clipboard."),
    "dict.model":          ("Модель", "Model"),
    "dict.device":         ("Вычислитель", "Compute device"),
    "dict.compute":        ("Точность", "Precision"),
    "dict.download":       ("Скачать модель", "Download model"),
    "dict.redownload":     ("Скачать заново", "Re-download"),
    "dict.downloading":    ("Загрузка…", "Downloading…"),
    "dict.dl_ready":       ("Модель «{name}» готова", "Model “{name}” is ready"),
    "dict.dl_missing":     ("Модель «{name}» ещё не скачана",
                            "Model “{name}” is not downloaded yet"),
    "dict.dl_progress":    ("Скачиваю «{name}» — это может занять несколько минут…",
                            "Downloading “{name}” — this can take a few minutes…"),

    # ── settings: vocabulary ────────────────────────────────────────── #
    "voc.head":            ("Словарь", "Vocabulary"),
    "voc.sub":             ("Приучите распознавание к вашим терминам и именам.",
                            "Teach the recogniser your terms and names."),
    "voc.terms":           ("Термины", "Terms"),
    "voc.terms_hint":      ("По одному в строке. Подсказывает движку, как их писать.",
                            "One per line. Hints the engine how to spell them."),
    "voc.corrections":     ("Замены", "Replacements"),
    "voc.corr_hint":       ("По строке в формате  услышано = правильно\n"
                            "Заполняется само, когда вы правите фразу в истории.",
                            "One per line as  heard = correct\n"
                            "Filled in automatically when you fix a phrase in the history."),

    # ── settings: reading ───────────────────────────────────────────── #
    "read.head":           ("Чтение вслух", "Read aloud"),
    "read.sub":            ("Выделите текст и вызовите чтение жестом ниже.",
                            "Select some text, then trigger reading with the gesture below."),
    "read.trigger":        ("Вызов", "Trigger"),
    "read.trigger.gesture": ("Двойное нажатие клавиши диктовки",
                             "Double-tap the dictation key"),
    "read.trigger.custom": ("Отдельная клавиша", "A separate key"),
    "read.voice_engine":   ("Голос", "Voice"),
    "read.engine.online":  ("Онлайн", "Online"),
    "read.engine.offline": ("Офлайн", "Offline"),
    "read.engine.online_hint":  ("Голоса Microsoft Edge. Живее, нужен интернет.",
                                 "Microsoft Edge voices. Livelier; needs internet."),
    "read.engine.offline_hint": ("Голоса Piper на вашем компьютере. Без интернета.",
                                 "Piper voices on your machine. No internet needed."),
    "read.voice":          ("Голос", "Voice"),
    "read.voice_ru":       ("Русский голос", "Russian voice"),
    "read.voice_en":       ("Английский голос", "English voice"),
    "read.speed":          ("Скорость", "Speed"),
    "read.volume":         ("Громкость", "Volume"),
    "read.pitch":          ("Тон", "Pitch"),
    "read.route_en":       ("Английские слова читать английским голосом",
                            "Read English words with the English voice"),
    "read.accent":         ("Исправлять ударения", "Fix Russian stress"),
    "read.download":       ("Скачать голоса", "Download voices"),
    "read.redownload":     ("Скачать заново", "Re-download"),
    "read.voices_ready":   ("Голоса готовы", "Voices ready"),
    "read.voices_missing": ("Не скачано: {names}", "Not downloaded: {names}"),
    "read.test":           ("Прослушать", "Play sample"),
    "read.stop":           ("Стоп", "Stop"),
    "read.speaking":       ("Читаю…", "Speaking…"),
    "read.size_hint":      ("Каждый голос ≈ 60 МБ, модель ударений ≈ 700 МБ.",
                            "Each voice ≈ 60 MB, the stress model ≈ 700 MB."),

    # ── settings: general ───────────────────────────────────────────── #
    "gen.head":            ("Общее", "General"),
    "gen.mic":             ("Микрофон", "Microphone"),
    "gen.mic_test":        ("Проверить", "Test"),
    "gen.mic_testing":     ("Говорите…", "Speak now…"),
    "gen.mic_play":        ("Прослушать", "Play back"),
    "gen.mic_ok":          ("Записано — нажмите «Прослушать»",
                            "Recorded — click “Play back”"),
    "gen.sample_rate":     ("Частота дискретизации", "Sample rate"),
    "gen.ui_language":     ("Язык интерфейса", "Interface language"),
    "gen.autostart":       ("Запускать вместе с Windows", "Start with Windows"),
    "gen.sounds":          ("Звуковые сигналы", "Sound cues"),
    "gen.notifications":   ("Уведомления Windows", "Windows notifications"),
    "gen.hud":             ("Показывать индикатор внизу экрана",
                            "Show the indicator at the bottom of the screen"),
    "gen.history":         ("Хранить историю диктовок", "Keep dictation history"),
    "gen.theme":           ("Оформление", "Appearance"),
    "gen.theme.system":    ("Как в системе", "Match system"),
    "gen.theme.light":     ("Светлое", "Light"),
    "gen.theme.dark":      ("Тёмное", "Dark"),
    "gen.restart_hint":    ("Изменения применятся после перезапуска.",
                            "Takes effect after a restart."),

    # ── settings: about ─────────────────────────────────────────────── #
    "about.head":          ("О программе", "About"),
    "about.version":       ("Версия", "Version"),
    "about.logs":          ("Открыть папку с логами", "Open the log folder"),
    "about.models":        ("Модели занимают на диске: {size}",
                            "Models on disk: {size}"),
    "about.models_open":   ("Открыть папку с моделями", "Open the model folder"),
    "about.calc":          ("Считаю…", "Calculating…"),
    "about.hotkeys":       ("Жесты", "Gestures"),
    "about.rerun_setup":   ("Пройти настройку заново", "Run the setup wizard again"),
    "about.rerun_done":    ("Мастер откроется при следующем запуске программы.",
                            "The wizard will open the next time the app starts."),

    # ── history window ──────────────────────────────────────────────── #
    "hist.title":          ("История диктовок", "Dictation history"),
    "hist.empty":          ("Здесь появятся ваши продиктованные фразы.",
                            "Your dictated phrases will show up here."),
    "hist.paste":          ("Вставить", "Paste"),
    "hist.copy":           ("Копировать", "Copy"),
    "hist.fix":            ("Исправить", "Fix"),
    "hist.delete":         ("Удалить", "Delete"),
    "hist.clear":          ("Очистить всё", "Clear all"),
    "hist.copied":         ("Скопировано", "Copied"),
    "hist.just_now":       ("только что", "just now"),
    "hist.close":          ("Закрыть", "Close"),

    # ── fix dialog ──────────────────────────────────────────────────── #
    "fix.title":           ("Исправить фразу", "Fix phrase"),
    "fix.hint":            ("Поправьте ошибки — программа запомнит их и будет\n"
                            "исправлять сама в следующий раз.",
                            "Correct the mistakes — the app remembers them and\n"
                            "fixes them for you next time."),
    "fix.save":            ("Сохранить и запомнить", "Save & learn"),

    # ── onboarding ──────────────────────────────────────────────────── #
    "onb.title":           ("Добро пожаловать", "Welcome"),
    "onb.step":            ("Шаг {n} из {total}", "Step {n} of {total}"),
    "onb.next":            ("Далее", "Next"),
    "onb.back":            ("Назад", "Back"),
    "onb.finish":          ("Начать пользоваться", "Start using it"),
    "onb.skip":            ("Пропустить настройку", "Skip setup"),
    "onb.s1.head":         ("Выберите язык и микрофон",
                            "Pick a language and a microphone"),
    "onb.s2.head":         ("Как распознавать речь?", "How should speech be recognised?"),
    "onb.s2.online":       ("Онлайн — быстро и точно",
                            "Online — fast and accurate"),
    "onb.s2.online_body":  ("Нужен бесплатный ключ Google AI Studio или Groq.",
                            "Needs a free Google AI Studio or Groq key."),
    "onb.s2.offline":      ("Офлайн — приватно", "Offline — private"),
    "onb.s2.offline_body": ("Ничего не уходит в интернет. Нужно скачать модель.",
                            "Nothing leaves your PC. A model download is required."),
    "onb.s2.offline_note": ("Модель скачается при первом использовании — или сразу,\n"
                            "в Настройках → Диктовка.",
                            "The model downloads on first use — or right away,\n"
                            "in Settings → Dictation."),
    "onb.mic_ok":          ("Микрофон слышит вас", "The microphone hears you"),
    "onb.mic_silent":      ("Тишина — проверьте, тот ли микрофон выбран.",
                            "Silence — check that the right microphone is selected."),
    "onb.s3.head":         ("Всё готово", "You're all set"),
    "onb.s3.body":         ("Программа живёт в системном трее. Вот её жесты:",
                            "The app lives in the system tray. Here are its gestures:"),
    "onb.s3.try":          ("Попробуйте прямо сейчас: откройте любое поле ввода\n"
                            "и удерживайте клавишу диктовки.",
                            "Try it now: click into any text field\n"
                            "and hold the dictation key."),
}


def set_language(lang: str) -> None:
    global _lang
    _lang = lang if lang in LANGUAGES else "ru"


def get_language() -> str:
    return _lang


def t(key: str, **fmt) -> str:
    pair = STRINGS.get(key)
    if pair is None:
        return key
    text = pair[0] if _lang == "ru" else pair[1]
    return text.format(**fmt) if fmt else text
