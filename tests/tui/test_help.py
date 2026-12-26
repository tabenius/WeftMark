from __future__ import annotations

import asyncio
import inspect

from textual.app import App
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Static

from weftmark.tui import screens as tui_screens
from weftmark.tui.screens import (
    ChangeSetDetailScreen,
    ChangeSetListScreen,
    HelpScreen,
    TutorialScreen,
)

from tests.tui.test_screens import make_status


def run(coro):
    return asyncio.run(coro)


SCREENS = [
    value
    for value in vars(tui_screens).values()
    if inspect.isclass(value) and issubclass(value, Screen) and value is not Screen
    and value.__module__ == tui_screens.__name__
]


def merged(screen: type[Screen]) -> list[Binding]:
    # Textual dispatches from the class's merged map (own plus inherited
    # BINDINGS); reading only BINDINGS would miss what a subclass inherits.
    return [
        binding
        for bindings in screen._merged_bindings.key_to_bindings.values()
        for binding in bindings
        if not binding.action.startswith(("app.", "screen."))
    ]


def test_every_screen_binding_dispatches() -> None:
    assert len(SCREENS) >= 7
    for screen in SCREENS:
        for binding in merged(screen):
            assert isinstance(binding, Binding)
            assert binding.description, (screen.__name__, binding.key)
            assert callable(getattr(screen, "action_" + binding.action, None)), (
                screen.__name__, binding.action,
            )


def test_help_is_reachable_everywhere_but_on_help_itself() -> None:
    for screen in SCREENS:
        actions = {binding.action for binding in merged(screen)}
        assert ("help" in actions) is (screen is not HelpScreen), screen.__name__
        assert "back" in actions or screen is ChangeSetListScreen, screen.__name__


class _HarnessApp(App):
    def __init__(self, statuses=()) -> None:
        super().__init__()
        self._statuses = statuses

    def on_mount(self) -> None:
        self.push_screen(ChangeSetListScreen(self._statuses))


def help_text(app: App) -> str:
    assert isinstance(app.screen, HelpScreen)
    return str(app.screen.query_one("#inspector", Static).render())


def row(text: str, description: str) -> str:
    return next(line for line in text.splitlines() if line.endswith("  " + description))


async def _list_help_shows_what_the_dispatcher_resolves():
    app = _HarnessApp((make_status("cs-1"),))
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("question_mark")
        await pilot.pause()
        text = help_text(app)

        assert text.startswith("Keys: Change Set list\nRead-only:")
        this_screen, in_list, everywhere = (
            text.split("\nThis screen\n")[1].split("\nIn the list\n")[0],
            text.split("\nIn the list\n")[1].split("\nEverywhere\n")[0],
            text.split("\nEverywhere\n")[1],
        )
        assert row(this_screen, "Open").split() == ["l", "/", "⏎", "Open"]
        assert row(this_screen, "Down").split()[:3] == ["j", "/", "↓"]
        assert "?" in row(this_screen, "Help")
        assert "pgdn" in in_list
        assert "^q" in everywhere and row(everywhere, "Command palette")
        for noise in ("question_mark", "Focus Next", "Copy selected", "Cursor left", "Scroll Right"):
            assert noise not in text


def test_list_help_shows_what_the_dispatcher_resolves() -> None:
    run(_list_help_shows_what_the_dispatcher_resolves())


async def _left_and_right_mirror_h_and_l_and_help_nests_nowhere():
    app = _HarnessApp((make_status("cs-1"),))
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, ChangeSetDetailScreen)

        await pilot.press("question_mark")
        await pilot.pause()
        text = help_text(app)
        assert text.startswith("Keys: Change Set detail")
        assert row(text, "Back").split()[:5] == ["h", "/", "esc", "/", "←"]
        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(app.screen, HelpScreen)  # help offers no help of its own

        await pilot.press("left")
        await pilot.pause()
        assert isinstance(app.screen, ChangeSetDetailScreen)
        await pilot.press("left")
        await pilot.pause()
        assert isinstance(app.screen, ChangeSetListScreen)

        await pilot.press("t")
        await pilot.pause()
        assert isinstance(app.screen, TutorialScreen)
        page = app.screen.query_one("#tutorial", Static)
        await pilot.press("right", "l")
        assert str(page.render()).startswith("Guided tour 3/")
        await pilot.press("left")
        await pilot.pause()
        assert isinstance(app.screen, ChangeSetListScreen)


def test_left_and_right_mirror_h_and_l_and_help_nests_nowhere() -> None:
    run(_left_and_right_mirror_h_and_l_and_help_nests_nowhere())
