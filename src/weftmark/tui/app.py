"""The terminal reviewer's Textual App and CLI/console-script entry points."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence

from textual.app import App
from textual.binding import Binding
from textual.filter import Monochrome
from textual.theme import Theme

from weftmark._vendor import ragbaz_design as design
from weftmark.application.status import WorkspaceStatus
from weftmark.tui.data import TuiError, load_workspace_status
from weftmark.tui.screens import ChangeSetListScreen, SettingsScreen
from weftmark.tui.settings import (
    THEME_CHOICES,
    SettingsError,
    add_tui_arguments,
    UiSettings,
    effective_theme,
    glyph_mode,
    load_settings,
)

# Mirrors weftmark.cli.main.EXIT_INVALID. Duplicated (not imported) so that
# weftmark.tui.app never depends on weftmark.cli.main — importing the base
# CLI module from here would work against the module boundary this package
# is built around (the base CLI must never import Textual, and this keeps
# the dependency arrow pointing the same direction it already does).
_EXIT_INVALID = 2


def _is_dark(colour: str) -> bool:
    red, green, blue = design.rgb(colour)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue < 128


def ragbaz_theme(name: str) -> Theme:
    """A Textual theme fed only from design roles, never literal colours.

    ``mono`` defines no colours by design; it borrows ragbaz-night's ground
    and the app renders it through Textual's Monochrome filter, leaving bold,
    dim and reverse as the only signals.
    """
    roles = design.THEMES["ragbaz-night" if name in design.COLORLESS_THEMES else name]
    return Theme(
        name=name,
        primary=roles["edge.focus"],
        secondary=roles["ink.code"],
        accent=roles["ink.link"],
        warning=roles["status.warn"],
        error=roles["status.error"],
        success=roles["status.ok"],
        foreground=roles["ink.body"],
        background=roles["surface.page"],
        surface=roles["surface.inset"],
        panel=roles["surface.chrome"],
        dark=_is_dark(roles["surface.page"]),
    )


class ReviewApp(App):
    TITLE = "WeftMark Review"
    BINDINGS = [Binding("o", "settings", "Settings", show=True)]

    def __init__(
        self,
        *,
        repo: str,
        ledger_override: str | None,
        initial_status: WorkspaceStatus,
        settings: UiSettings | None = None,
        env: Mapping[str, str] | None = None,
        isatty: bool | None = None,
    ) -> None:
        super().__init__()
        self._repo = repo
        self._ledger_override = ledger_override
        self._workspace_status = initial_status
        self._env = dict(os.environ if env is None else env)
        self._isatty = sys.stdout.isatty() if isatty is None else isatty
        # Read before Textual swaps sys.stdout for its own capture object.
        self._encoding = getattr(sys.stdout, "encoding", None)
        self.settings = settings or UiSettings()
        self.glyph_mode = "unicode"
        self.effective_theme = design.DEFAULT_THEME
        for name in THEME_CHOICES[1:]:
            self.register_theme(ragbaz_theme(name))

    def on_mount(self) -> None:
        self.apply_settings(self.settings)
        self.push_screen(ChangeSetListScreen(self._workspace_status.change_sets))

    def apply_settings(self, settings: UiSettings) -> None:
        """Make ``settings`` live: theme, mono filter and glyph set."""
        self.settings = settings
        self.effective_theme = effective_theme(settings, self._env, self._isatty)
        self.glyph_mode = glyph_mode(settings, self._encoding)
        mono = self.effective_theme in design.COLORLESS_THEMES
        # Textual adds Monochrome itself for NO_COLOR; an explicit theme choice
        # overrides that, as no-color.org asks of per-instance configuration.
        self._filters[:] = [
            value for value in self._filters if not isinstance(value, Monochrome)
        ] + ([Monochrome()] if mono else [])
        self.theme = self.effective_theme
        self.refresh(repaint=True)

    def action_settings(self) -> None:
        if not isinstance(self.screen, SettingsScreen):
            self.push_screen(SettingsScreen())

    def reload_status(self) -> WorkspaceStatus:
        status = load_workspace_status(self._repo, self._ledger_override)
        self._workspace_status = status
        return status


def _emit_error(message: str, *, json_output: bool) -> None:
    """Mirrors weftmark.cli.main._emit_error's tiny if/else — not real
    business logic, so duplicating it here (rather than importing from
    weftmark.cli.main) keeps this module free of a dependency on the base
    CLI module."""

    if json_output:
        print(json.dumps({"ok": False, "error": message}, sort_keys=True))
    else:
        print(f"error: {message}", file=sys.stderr)


def run_tui(
    repo: str,
    ledger_override: str | None,
    *,
    json_output: bool = False,
    theme: str | None = None,
    nerd_font: bool | None = None,
) -> int:
    try:
        settings = load_settings(theme=theme, nerd_font=nerd_font)
        initial_status = load_workspace_status(repo, ledger_override)
    except (SettingsError, TuiError) as error:
        _emit_error(str(error), json_output=json_output)
        return _EXIT_INVALID
    app = ReviewApp(
        repo=repo,
        ledger_override=ledger_override,
        initial_status=initial_status,
        settings=settings,
    )
    app.run()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="weftmark-tui")
    parser.add_argument("--repo", default=".", help="path inside the Git repository")
    parser.add_argument("--ledger", help="override the local JSONL ledger path")
    add_tui_arguments(parser)
    args = parser.parse_args(argv)
    return run_tui(args.repo, args.ledger, theme=args.theme, nerd_font=args.nerd_font)


if __name__ == "__main__":
    sys.exit(main())
