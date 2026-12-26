from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from textual.filter import Monochrome
from textual.widgets import DataTable, Static

import weftmark._vendor as vendor
from weftmark._vendor import ragbaz_design as design
from weftmark.tui.app import ReviewApp, ragbaz_theme, run_tui
from weftmark.tui.screens import ChangeSetListScreen, HelpScreen, SettingsScreen, binding_help
from weftmark.tui.settings import (
    SettingsError,
    UiSettings,
    effective_theme,
    glyph_mode,
    load_settings,
    save_settings,
)

from tests.tui.test_screens import make_status

TTY = {"TERM": "xterm-256color"}


def run(coro):
    return asyncio.run(coro)


def env_with_config(tmp_path: Path, text: str | None = None, **extra: str) -> dict[str, str]:
    if text is not None:
        path = tmp_path / "ragbaz" / "weftmark.toml"
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
    return {"XDG_CONFIG_HOME": str(tmp_path), **extra}


def test_layers_resolve_low_to_high_and_remember_their_origin(tmp_path: Path) -> None:
    assert load_settings(env=env_with_config(tmp_path)) == UiSettings()

    env = env_with_config(tmp_path, '[ui]\ntheme = "ragbaz-white"\nnerd_font = true\n')
    from_file = load_settings(env=env)
    assert (from_file.theme, from_file.nerd_font) == ("ragbaz-white", True)
    assert from_file.origins["theme"].startswith("config file ")

    env |= {"WEFTMARK_THEME": "ragbaz-night", "RAGBAZ_NERD_FONT": "0"}
    from_env = load_settings(env=env)
    assert (from_env.theme, from_env.nerd_font) == ("ragbaz-night", False)
    assert from_env.origins == {"theme": "WEFTMARK_THEME", "nerd_font": "RAGBAZ_NERD_FONT"}

    from_flags = load_settings(env=env, theme="mono", nerd_font=True)
    assert (from_flags.theme, from_flags.nerd_font) == ("mono", True)
    assert from_flags.origins == {"theme": "--theme", "nerd_font": "--nerd-font"}


def test_bad_settings_fail_loudly_with_their_source(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="unknown settings \\['colour'\\]"):
        load_settings(env=env_with_config(tmp_path / "typo", "[ui]\ncolour = true\n"))
    with pytest.raises(SettingsError, match="unknown theme 'sepia' from --theme"):
        load_settings(env=env_with_config(tmp_path / "clean"), theme="sepia")


def test_save_round_trips_through_the_config_file(tmp_path: Path) -> None:
    env = env_with_config(tmp_path)
    path = save_settings(UiSettings("ragbaz-night", True), env)
    loaded = load_settings(env=env)
    assert (loaded.theme, loaded.nerd_font) == ("ragbaz-night", True)
    assert loaded.origins["theme"] == f"config file {path}"


@pytest.mark.parametrize(
    ("env", "isatty", "expected"),
    [
        (TTY, True, design.DEFAULT_THEME),
        ({**TTY, "NO_COLOR": ""}, True, "mono"),
        ({**TTY, "WEFTMARK_COLOR": "never"}, True, "mono"),
        ({"TERM": "dumb"}, True, "mono"),
        (TTY, False, "mono"),
        ({**TTY, "FORCE_COLOR": "1"}, False, design.DEFAULT_THEME),
    ],
)
def test_auto_picks_mono_wherever_colour_is_unwanted(env, isatty, expected) -> None:
    assert effective_theme(UiSettings(), env, isatty) == expected


def test_an_explicit_theme_beats_no_color() -> None:
    settings = UiSettings("ragbaz-night")
    assert effective_theme(settings, {"NO_COLOR": "1"}, False) == "ragbaz-night"


def test_nerd_font_is_opt_in_never_detected() -> None:
    assert glyph_mode(UiSettings(), "utf-8") == "unicode"
    assert glyph_mode(UiSettings(), "ascii") == "ascii"
    assert glyph_mode(UiSettings(), None) == "ascii"
    assert glyph_mode(UiSettings(nerd_font=True), "ascii") == "nerd"


def test_vendored_design_module_matches_its_lock() -> None:
    folder = Path(vendor.__file__).parent
    lock = json.loads((folder / "vendor.lock.json").read_text(encoding="utf-8"))["ragbaz_design.py"]
    body = (folder / "ragbaz_design.py").read_bytes()
    assert hashlib.sha256(body).hexdigest() == lock["sha256"]
    assert design.source_digest == lock["source_digest"]


def test_textual_themes_come_only_from_design_roles() -> None:
    for name in ("ragbaz", "ragbaz-night", "ragbaz-white"):
        roles = design.THEMES[name]
        theme = ragbaz_theme(name)
        assert (theme.background, theme.foreground, theme.success) == (
            roles["surface.page"], roles["ink.body"], roles["status.ok"],
        )
    assert ragbaz_theme("ragbaz").dark is False
    assert ragbaz_theme("ragbaz-night").dark is True


def make_app(tmp_path: Path, settings: UiSettings | None = None, **env: str) -> ReviewApp:
    return ReviewApp(
        repo=str(tmp_path),
        ledger_override=None,
        initial_status=SimpleNamespace(change_sets=(make_status("cs-1"), make_status("cs-2"))),
        settings=settings,
        env={**TTY, "XDG_CONFIG_HOME": str(tmp_path), **env},
        isatty=True,
    )


def monochrome(app: ReviewApp) -> bool:
    return any(isinstance(value, Monochrome) for value in app._filters)


async def _auto_mono_and_explicit_theme(tmp_path: Path):
    app = make_app(tmp_path, NO_COLOR="1")
    async with app.run_test() as pilot:
        await pilot.pause()
        assert (app.theme, monochrome(app)) == ("mono", True)

    app = make_app(tmp_path, UiSettings("ragbaz-night"), NO_COLOR="1")
    async with app.run_test() as pilot:
        await pilot.pause()
        assert (app.theme, monochrome(app)) == ("ragbaz-night", False)


def test_auto_mono_and_explicit_theme_in_the_running_app(tmp_path: Path) -> None:
    run(_auto_mono_and_explicit_theme(tmp_path))


async def _settings_screen_changes_live_and_saves(tmp_path: Path):
    app = make_app(tmp_path)
    async with app.run_test() as pilot:
        await pilot.pause()
        table = app.screen.query_one(DataTable)
        marker = design.GLYPHS["marker_select"]
        assert table.get_cell("cs-1", "marker") == marker["unicode"]
        await pilot.press("down")
        await pilot.pause()
        assert (table.get_cell("cs-1", "marker"), table.get_cell("cs-2", "marker")) == (" ", marker["unicode"])

        await pilot.press("o")
        await pilot.pause()
        assert isinstance(app.screen, SettingsScreen)
        text = lambda: str(app.screen.query_one("#settings", Static).render())  # noqa: E731
        assert "auto, now ragbaz   (default)" in text()

        await pilot.press("c")
        assert app.theme == "ragbaz"
        assert "this session, unsaved" in text()
        await pilot.press("c", "c", "c")
        assert (app.theme, monochrome(app)) == ("mono", True)

        await pilot.press("n")
        assert app.glyph_mode == "nerd"
        assert table.get_cell("cs-2", "marker") == marker["nerd"]
        assert "Nerd Font    on" in text()

        await pilot.press("w")
        await pilot.pause()
        saved = load_settings(env={"XDG_CONFIG_HOME": str(tmp_path)})
        assert (saved.theme, saved.nerd_font) == ("mono", True)
        assert "this session" not in text()

        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(app.screen, HelpScreen)
        assert "Next theme" in str(app.screen.query_one("#inspector", Static).render())


def test_settings_screen_changes_live_and_saves(tmp_path: Path) -> None:
    run(_settings_screen_changes_live_and_saves(tmp_path))


async def _ascii_help_names_keys_in_words(tmp_path: Path):
    app = make_app(tmp_path)
    async with app.run_test() as pilot:
        await pilot.pause()
        app.glyph_mode = "ascii"
        text = binding_help(app.screen)
        assert "j / down" in text and "l / enter" in text
        assert "↓" not in text and "⏎" not in text
        assert ["o", "Settings"] in [line.split() for line in text.split("\nEverywhere\n")[1].splitlines()]


def test_ascii_help_names_keys_in_words(tmp_path: Path) -> None:
    run(_ascii_help_names_keys_in_words(tmp_path))


def test_run_tui_rejects_an_unknown_theme_before_opening(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert run_tui(str(tmp_path), None, theme="sepia") == 2
    assert "unknown theme 'sepia' from --theme" in capsys.readouterr().err
