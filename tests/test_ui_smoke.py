"""Every window gets built and torn down once, in both interface languages.

This is deliberately shallow: it does not assert on layout, only that nothing
raises. That is enough to catch the failure mode these tests exist for — a
customtkinter major bump renaming or removing a widget option, which otherwise
only shows up when a user opens the window.

Skipped where there is no display (CI without a desktop session).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

tk = pytest.importorskip("tkinter")


@pytest.fixture(scope="session")
def root():
    # One root for the whole run: Tk does not survive being created and
    # destroyed a dozen times in a single process, and a test that quietly
    # skips itself is worse than no test.
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("no display available")
    r.withdraw()
    yield r
    try:
        r.destroy()
    except Exception:
        pass


@pytest.fixture
def app_config(tmp_path, monkeypatch):
    import config
    import history
    import vocabulary
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(vocabulary, "VOCAB_PATH", tmp_path / "vocabulary.json")
    monkeypatch.setattr(history, "HISTORY_PATH", tmp_path / "history.json")
    return config.Config()


def dispatch(fn, *args):
    fn(*args)


@pytest.mark.parametrize("language", ["ru", "en"])
def test_settings_window_builds_every_page(root, app_config, language):
    from i18n import set_language
    import settings_dialog
    from vocabulary import Vocabulary

    set_language(language)
    dlg = settings_dialog.SettingsDialog(app_config, Vocabulary(), None, dispatch)
    try:
        for key, _ in settings_dialog.SettingsDialog.NAV:
            dlg._select(key)
            root.update()
        # Exercise the panel swaps, which are where the layout logic lives.
        dlg._engine_var.set(settings_dialog.t("dict.engine.offline"))
        dlg._sync_engine()
        dlg._quality_var.set(settings_dialog.t("set.advanced"))
        dlg._sync_quality()
        dlg._read_trigger_var.set(settings_dialog.t("read.trigger.custom"))
        dlg._sync_read_trigger()
        dlg._tts_engine_var.set(settings_dialog.t("read.engine.offline"))
        dlg._sync_tts_engine()
        dlg._mode_var.set(settings_dialog.t("dict.mode.toggle"))
        dlg._sync_mode_hint()
        root.update()
    finally:
        dlg._close()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_history_and_fix_windows_build(root, app_config, language):
    from history import History
    from i18n import set_language
    import ui_history
    from vocabulary import Vocabulary

    set_language(language)
    hist = History(app_config)
    hist.add("тестовая фраза")
    win = ui_history.HistoryWindow(hist, Vocabulary(), lambda _t: None, lambda _t: None)
    root.update()
    win._close()

    fix = ui_history.FixDialog(Vocabulary(), "тест")
    root.update()
    fix._close()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_onboarding_walks_all_steps(root, app_config, language):
    from i18n import set_language
    import onboarding

    set_language(language)
    wizard = onboarding.Onboarding(app_config, dispatch, on_done=lambda: None)
    try:
        for _ in range(onboarding.TOTAL_STEPS - 1):
            wizard._step += 1
            wizard._render()
            root.update()
    finally:
        wizard._win.destroy()


def test_hud_renders_every_state(root):
    from hud import Hud
    from i18n import set_language

    set_language("ru")
    hud = Hud(root, lambda: 0.4, lambda: 3.0)
    try:
        for show in (hud.show_recording, hud.show_transcribing, hud.show_speaking):
            show()
            root.update()
    finally:
        hud.hide()


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.0])
def test_hud_scales_with_display_dpi(root, monkeypatch, scale):
    """Sizes must follow the monitor's DPI, not its resolution — otherwise the
    pill is a postage stamp on 4K and oversized on Full HD."""
    import hud

    monkeypatch.setattr(hud, "_active_monitor_scale", lambda: scale)
    pill = hud.Hud(root, lambda: 0.5, lambda: 3.0)
    try:
        pill.show_recording()
        root.update()
        assert pill._scale == pytest.approx(scale)
        # Baseline is the 100% size; everything should track it proportionally.
        assert pill._win.winfo_width() > 100 * scale
    finally:
        pill.hide()


def test_hud_rebuilds_when_moved_to_a_different_scale(root, monkeypatch):
    """Widget sizes are baked in at build time, so a move between a 100% and a
    150% display has to rebuild rather than reposition."""
    import hud

    monkeypatch.setattr(hud, "_active_monitor_scale", lambda: 1.0)
    pill = hud.Hud(root, lambda: 0.5, lambda: 3.0)
    try:
        pill.show_recording()
        root.update()
        narrow = pill._win.winfo_width()

        monkeypatch.setattr(hud, "_active_monitor_scale", lambda: 2.0)
        pill.show_recording()
        root.update()

        assert pill._scale == pytest.approx(2.0)
        assert pill._win.winfo_width() > narrow * 1.5
    finally:
        pill.hide()


def test_hud_sits_bottom_centre(root):
    from hud import Hud, _active_monitor_rect

    hud = Hud(root, lambda: 0.4, lambda: 3.0)
    try:
        hud.show_recording()
        root.update()
        win = hud._win
        left, top, sw, sh = _active_monitor_rect(root.winfo_screenwidth(),
                                                 root.winfo_screenheight())
        centre_error = abs((win.winfo_x() + win.winfo_width() // 2) - (left + sw // 2))
        gap = (top + sh) - (win.winfo_y() + win.winfo_height())
        assert centre_error <= 1, "indicator drifted off centre"
        assert abs(gap - sh // 10) <= 2, "indicator is not a tenth of a screen up"
    finally:
        hud.hide()
