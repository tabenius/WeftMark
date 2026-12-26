from __future__ import annotations

import asyncio
import shlex

import pytest
from textual.app import App
from textual.widgets import Static

from weftmark.cli.main import build_parser
from weftmark.tui.formatting import _TUTORIAL_STEPS, tutorial_page, tutorial_steps
from weftmark.tui.screens import (
    ChangeSetDetailScreen,
    ChangeSetListScreen,
    TextInspectorScreen,
    TutorialScreen,
    binding_keys,
    empty_workspace_text,
)


def run(coro):
    return asyncio.run(coro)


def live_keys() -> dict[str, str]:
    return binding_keys(ChangeSetListScreen, ChangeSetDetailScreen)


def quoted_commands(text: str) -> list[list[str]]:
    return [
        shlex.split(line.strip())[1:]
        for line in text.splitlines()
        if line.strip().startswith("weftmark ")
    ]


def test_every_tour_command_parses_with_the_real_cli() -> None:
    parser = build_parser()
    commands = [
        argv
        for _, body in tutorial_steps(live_keys())
        for argv in quoted_commands(body)
    ] + quoted_commands(empty_workspace_text())

    assert len(commands) >= 9
    for argv in commands:
        parser.parse_args(argv)  # SystemExit fails the test with the usage error


def test_tour_keys_come_from_bindings_that_dispatch() -> None:
    keys = live_keys()
    for _, body in _TUTORIAL_STEPS:
        for action in ("refresh", "select", "evidence", "review", "handoff", "git"):
            if "{" + action + "}" in body:
                assert action in keys
    rendered = tutorial_steps(keys)
    assert not any("{" in body for _, body in rendered)
    assert f"press {keys['evidence']} to inspect" in rendered[2][1]


def test_a_rebind_changes_the_tour_text() -> None:
    keys = {**live_keys(), "evidence": "E"}
    assert "press E to inspect" in tutorial_steps(keys)[2][1]


def test_tour_page_numbers_and_rejects_unknown_placeholder() -> None:
    steps = tutorial_steps(live_keys())
    assert tutorial_page(steps, 0).startswith(f"Guided tour 1/{len(steps)}: ")
    with pytest.raises(KeyError):
        tutorial_steps({})


class _HarnessApp(App):
    def on_mount(self) -> None:
        self.push_screen(ChangeSetListScreen(()))


async def _empty_list_offers_the_tour_and_tour_pages_safely():
    app = _HarnessApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        message = str(app.screen.query_one("#empty-message", Static).render())
        assert "Press t for a guided tour" in message

        await pilot.press("t")
        await pilot.pause()
        assert isinstance(app.screen, TutorialScreen)
        page = app.screen.query_one("#tutorial", Static)
        assert str(page.render()).startswith("Guided tour 1/")

        await pilot.press("p")
        assert str(page.render()).startswith("Guided tour 1/")
        await pilot.press("n", "n")
        assert str(page.render()).startswith("Guided tour 3/")
        assert "weftmark evidence run" in str(page.render())
        for _ in range(10):
            await pilot.press("n")
        assert str(page.render()).startswith(f"Guided tour {len(_TUTORIAL_STEPS)}/")

        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(app.screen, TextInspectorScreen)
        help_rows = str(app.screen.query_one("#inspector", Static).render()).splitlines()
        assert ["n", "/", "l", "/", "→", "Next"] in [line.split() for line in help_rows]
        await pilot.press("h")
        await pilot.pause()
        await pilot.press("h")
        await pilot.pause()
        assert isinstance(app.screen, ChangeSetListScreen)


def test_empty_list_offers_the_tour_and_tour_pages_safely() -> None:
    run(_empty_list_offers_the_tour_and_tour_pages_safely())
