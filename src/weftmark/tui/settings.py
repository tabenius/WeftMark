"""Terminal reviewer settings: theme and glyphs, with visible provenance.

One schema, layered low to high, following the ragbaz configuration proposal
(design-system/docs/configuration.md):

1. defaults — ``theme = "auto"``, ``nerd_font = false``;
2. config file — ``[ui]`` in ``$XDG_CONFIG_HOME/ragbaz/weftmark.toml``
   (``~/.config/...`` when unset); unknown keys are an error, not a warning;
3. environment — ``WEFTMARK_THEME``, and the fleet-wide ``RAGBAZ_NERD_FONT``;
4. CLI flags — ``weftmark tui --theme ... --nerd-font/--no-nerd-font``;
5. in-TUI changes — live at once; persisted only by an explicit save.

Every effective value remembers where it came from, so a surprising look is
diagnosable rather than arguable. Nerd Font is opt-in and never detected.
``auto`` resolves to ``mono`` whenever colour would be wrong — NO_COLOR,
WEFTMARK_COLOR=never, TERM=dumb, or no terminal — the same rules as the CLI.
"""

from __future__ import annotations

import argparse
import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Mapping

from weftmark._vendor import ragbaz_design as design

AUTO = "auto"
THEME_CHOICES: tuple[str, ...] = (AUTO, *sorted(design.THEMES, key=lambda n: (n == "mono", n)))
_KEYS = {"theme", "nerd_font"}
_FALSE = {"", "0", "false", "no", "off"}


class SettingsError(ValueError):
    """Raised for an invalid settings value or config file."""


@dataclass(frozen=True, slots=True)
class UiSettings:
    theme: str = AUTO
    nerd_font: bool = False
    origins: Mapping[str, str] = field(
        default_factory=lambda: {"theme": "default", "nerd_font": "default"}
    )

    def changed(self, **values: object) -> UiSettings:
        """An in-TUI change: applied now, saved only on request."""
        origins = dict(self.origins)
        origins.update({key: "this session, unsaved" for key in values})
        return replace(self, **values, origins=origins)  # type: ignore[arg-type]


def config_path(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("XDG_CONFIG_HOME") or str(Path(env.get("HOME", "~")).expanduser() / ".config")
    return Path(base) / "ragbaz" / "weftmark.toml"


def load_settings(
    *,
    env: Mapping[str, str] | None = None,
    theme: str | None = None,
    nerd_font: bool | None = None,
) -> UiSettings:
    """Resolve the layers; ``theme``/``nerd_font`` are the CLI flags."""
    env = os.environ if env is None else env
    values: dict[str, object] = {"theme": AUTO, "nerd_font": False}
    origins = {"theme": "default", "nerd_font": "default"}

    path = config_path(env)
    if path.is_file():
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as error:
            raise SettingsError(f"cannot read {path}: {error}") from error
        ui = data.get("ui", {})
        unknown = (set(data) - {"ui"}) | (set(ui) - _KEYS if isinstance(ui, dict) else set())
        if not isinstance(ui, dict) or unknown:
            raise SettingsError(f"{path}: unknown settings {sorted(unknown) or ['ui']}")
        for key, value in ui.items():
            values[key] = value
            origins[key] = f"config file {path}"

    if env.get("WEFTMARK_THEME"):
        values["theme"], origins["theme"] = env["WEFTMARK_THEME"], "WEFTMARK_THEME"
    if "RAGBAZ_NERD_FONT" in env:
        values["nerd_font"] = env["RAGBAZ_NERD_FONT"].strip().lower() not in _FALSE
        origins["nerd_font"] = "RAGBAZ_NERD_FONT"
    if theme is not None:
        values["theme"], origins["theme"] = theme, "--theme"
    if nerd_font is not None:
        values["nerd_font"] = nerd_font
        origins["nerd_font"] = "--nerd-font" if nerd_font else "--no-nerd-font"

    if values["theme"] not in THEME_CHOICES:
        raise SettingsError(
            f"unknown theme {values['theme']!r} from {origins['theme']}; "
            f"choose one of {', '.join(THEME_CHOICES)}"
        )
    if not isinstance(values["nerd_font"], bool):
        raise SettingsError(f"nerd_font must be true or false ({origins['nerd_font']})")
    return UiSettings(str(values["theme"]), bool(values["nerd_font"]), origins)


def save_settings(settings: UiSettings, env: Mapping[str, str] | None = None) -> Path:
    """Write the effective theme and glyph choice to the config file."""
    path = config_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# written by weftmark tui; unknown keys are an error\n"
        "[ui]\n"
        f'theme = "{settings.theme}"\n'
        f"nerd_font = {'true' if settings.nerd_font else 'false'}\n",
        encoding="utf-8",
    )
    return path


def colour_allowed(env: Mapping[str, str], isatty: bool) -> bool:
    """The CLI's colour rules (docs/CLI.md), so both surfaces agree."""
    if "NO_COLOR" in env:
        return False
    preference = env.get("WEFTMARK_COLOR", "").strip().lower()
    if preference in {"never", "always"}:
        return preference == "always"
    if any(env.get(name, "").strip().lower() not in _FALSE for name in ("FORCE_COLOR", "CLICOLOR_FORCE")):
        return True
    if env.get("TERM") == "dumb" or env.get("CLICOLOR") == "0":
        return False
    return isatty


def effective_theme(settings: UiSettings, env: Mapping[str, str], isatty: bool) -> str:
    """``auto`` becomes ``mono`` where colour is unwanted, else the default."""
    if settings.theme != AUTO:
        return settings.theme
    return design.DEFAULT_THEME if colour_allowed(env, isatty) else "mono"


def glyph_mode(settings: UiSettings, encoding: str | None) -> str:
    """Nerd only on request; otherwise Unicode where the stream can carry it."""
    if settings.nerd_font:
        return "nerd"
    normalized = (encoding or "").lower().replace("-", "")
    return "unicode" if normalized in {"utf8", "utf16", "utf32"} else "ascii"


def glyph(key: str, mode: str) -> str:
    return design.GLYPHS[key][mode]


def add_tui_arguments(parser: argparse.ArgumentParser) -> None:
    """Shared with ``weftmark tui`` so both entry points accept the same flags."""
    parser.add_argument(
        "--theme",
        help=f"{', '.join(THEME_CHOICES)} (default: auto; mono when colour is off)",
    )
    parser.add_argument(
        "--nerd-font",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="use Nerd Font glyphs (opt-in; also RAGBAZ_NERD_FONT=1)",
    )

