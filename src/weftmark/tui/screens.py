"""Read-only Change Set list, detail and snapshot inspector screens."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static

from weftmark.application.status import ChangeSetStatus
from weftmark.tui.data import TuiError
from weftmark.tui.formatting import (
    detail_text,
    evidence_summary,
    inspector_text,
    sort_statuses,
    tutorial_page,
    tutorial_steps,
)
from weftmark.adapters.runtime_status import runtime_text


class ChangeSetListScreen(Screen):
    HELP_TITLE = "Change Set list"
    # The focused table dispatches Enter itself; it opens the row like `l`.
    HELP_ALIASES = {"select_cursor": "select"}
    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
        Binding("l", "select", "Open", show=True),
        Binding("r", "refresh", "Refresh", show=True),
        Binding("s", "system", "System / signing", show=True),
        Binding("t", "tutorial", "Guided tour", show=True),
        Binding("?", "help", "Help", show=True),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self, statuses: tuple[ChangeSetStatus, ...]) -> None:
        super().__init__()
        self._initial_statuses = statuses
        self._by_id: dict[str, ChangeSetStatus] = {}

    def compose(self) -> ComposeResult:
        yield Header()
        yield DataTable(id="change-sets")
        yield Static(empty_workspace_text(), id="empty-message", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.cursor_type = "row"
        table.add_columns("Change Set", "State", "Readiness", "Evidence", "Claim", "Blockers")
        self.set_statuses(self._initial_statuses)

    def set_statuses(self, statuses: tuple[ChangeSetStatus, ...]) -> None:
        ordered = sort_statuses(statuses)
        self._by_id = {status.id: status for status in ordered}
        table = self.query_one(DataTable)
        table.clear()
        for status in ordered:
            table.add_row(
                status.id,
                status.lifecycle_state,
                status.readiness,
                evidence_summary(status),
                ", ".join(status.active_claim_ids) or "unclaimed",
                str(len(status.scope_collisions)),
                key=status.id,
            )
        self.query_one("#empty-message", Static).display = not ordered

    def action_cursor_down(self) -> None:
        self.query_one(DataTable).action_cursor_down()

    def action_cursor_up(self) -> None:
        self.query_one(DataTable).action_cursor_up()

    def action_select(self) -> None:
        self.query_one(DataTable).action_select_cursor()

    def action_refresh(self) -> None:
        try:
            status = self.app.reload_status()  # type: ignore[attr-defined]
        except TuiError as error:
            self.notify(str(error), severity="error")
            return
        self.set_statuses(status.change_sets)

    def action_quit(self) -> None:
        self.app.exit()

    def action_system(self) -> None:
        self.app.push_screen(RuntimeScreen())

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen(self))

    def action_tutorial(self) -> None:
        self.app.push_screen(TutorialScreen())

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        status = self._by_id.get(str(event.row_key.value))
        if status is None:
            self.notify("Selected Change Set is no longer available.", severity="warning")
            return
        self.app.push_screen(ChangeSetDetailScreen(status))


class ChangeSetDetailScreen(Screen):
    HELP_TITLE = "Change Set detail"
    BINDINGS = [
        Binding("h,escape", "back", "Back", show=True),
        # Priority so the scroll view's own left/right never swallow it.
        Binding("left", "back", "Back", show=False, priority=True),
        Binding("s", "system", "System / signing", show=True),
        Binding("r", "refresh", "Refresh snapshot", show=True),
        Binding("e", "evidence", "Evidence", show=True),
        Binding("w", "review", "Review", show=True),
        Binding("d", "handoff", "Handoff", show=True),
        Binding("g", "git", "Git observation", show=True),
        Binding("?", "help", "Help", show=True),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self, status: ChangeSetStatus) -> None:
        super().__init__()
        self._status = status

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(Static(detail_text(self._status), id="detail", markup=False))
        yield Footer()

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_system(self) -> None:
        self.app.push_screen(RuntimeScreen())

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen(self))

    def action_evidence(self) -> None:
        self.app.push_screen(StatusInspectorScreen(self, "evidence"))

    def action_review(self) -> None:
        self.app.push_screen(StatusInspectorScreen(self, "review"))

    def action_handoff(self) -> None:
        self.app.push_screen(StatusInspectorScreen(self, "handoff"))

    def action_git(self) -> None:
        self.app.push_screen(StatusInspectorScreen(self, "git"))

    def action_refresh(self) -> bool:
        try:
            workspace = self.app.reload_status()  # type: ignore[attr-defined]
            status = next((item for item in workspace.change_sets if item.id == self._status.id), None)
            if status is None:
                raise TuiError("Selected Change Set is no longer available.")
        except TuiError as error:
            self.query_one("#detail", Static).update("Refresh failed; retained old snapshot.\n\n" + detail_text(self._status))
            self.notify(str(error), severity="error")
            return False
        self._status = status
        self.query_one("#detail", Static).update(detail_text(status))
        return True

    def action_quit(self) -> None:
        self.app.exit()


# Bindings the dispatcher resolves but a reader of this reviewer never needs:
# focus cycling, copy, and horizontal moves on a row cursor.
_HELP_NOISE = frozenset({
    "app.focus_next", "app.focus_previous", "screen.copy_text",
    "cursor_left", "cursor_right", "page_left", "page_right",
    "scroll_left", "scroll_right",
})
# Textual's own description is just "palette".
_HELP_DESCRIPTIONS = {"command_palette": "Command palette"}


def binding_help(screen: Screen) -> str:
    """Help from the bindings the dispatcher will actually resolve.

    ``active_bindings`` is Textual's own resolution order — focused widget,
    then screen, then app — so this cannot advertise a key that does nothing
    or omit one that does. A widget binding whose action the screen also binds
    (or aliases) joins the screen's row rather than repeating it.
    """
    app = screen.app
    aliases: dict[str, str] = getattr(screen, "HELP_ALIASES", {})
    own = {b.action for b in screen.BINDINGS if isinstance(b, Binding)}
    groups: dict[str, dict[str, tuple[list[str], str]]] = {
        "This screen": {}, "In the list": {}, "Scrolling": {}, "Everywhere": {},
    }
    # The screen's own key leads its row: "l / enter", not "enter / l".
    ordered = sorted(
        screen.active_bindings.values(),
        key=lambda active: (
            0 if active.node is screen else 2 if active.node is app else 1,
            active.binding.priority,  # hidden arrow aliases trail the visible key
        ),
    )
    for active in ordered:
        binding = active.binding
        if not active.enabled or binding.action in _HELP_NOISE:
            continue
        action = aliases.get(binding.action, binding.action)
        if active.node is app:
            group = "Everywhere"
        elif active.node is screen or action in own:
            group = "This screen"
        else:
            group = "In the list" if isinstance(active.node, DataTable) else "Scrolling"
        keys, description = groups[group].setdefault(
            action,
            (
                [],
                _HELP_DESCRIPTIONS.get(action)
                or binding.description
                or action.replace("_", " ").capitalize(),
            ),
        )
        label = app.get_key_display(binding)
        if label not in keys:
            keys.append(label)
    title = getattr(screen, "HELP_TITLE", type(screen).__name__)
    lines = [f"Keys: {title}", "Read-only: nothing here changes the ledger, Git or a forge."]
    for group, rows in groups.items():
        if not rows:
            continue
        width = max(len(" / ".join(keys)) for keys, _ in rows.values())
        lines += ["", group]
        lines += [
            f"  {' / '.join(keys).ljust(width)}  {description}"
            for keys, description in rows.values()
        ]
    return "\n".join(lines)


def binding_keys(*screens: type[Screen]) -> dict[str, str]:
    """Map each binding action to the first key that dispatches it."""
    keys: dict[str, str] = {}
    for screen in screens:
        for binding in screen.BINDINGS:
            if isinstance(binding, Binding):
                keys.setdefault(binding.action, binding.key.split(",")[0])
    return keys


def empty_workspace_text() -> str:
    tour = binding_keys(ChangeSetListScreen)["tutorial"]
    return (
        "No Change Sets in this workspace.\n"
        f"Press {tour} for a guided tour, or create one in a terminal:\n"
        "  weftmark changeset create my-change --goal \"...\" --scope file:src/**"
    )


class TutorialScreen(Screen):
    """A read-only tour of the CLI loop this reviewer observes."""

    BINDINGS = [
        Binding("n,l", "next", "Next", show=True),
        Binding("right", "next", "Next", show=False, priority=True),
        Binding("p", "previous", "Previous", show=True),
        Binding("?", "help", "Help", show=True),
        Binding("h,escape", "back", "Back", show=True),
        Binding("left", "back", "Back", show=False, priority=True),
        Binding("q", "quit", "Quit", show=True),
    ]
    HELP_TITLE = "Guided tour"

    def __init__(self) -> None:
        super().__init__()
        self._steps = tutorial_steps(binding_keys(ChangeSetListScreen, ChangeSetDetailScreen))
        self._index = 0

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(
            Static(tutorial_page(self._steps, 0), id="tutorial", markup=False)
        )
        yield Footer()

    def _show(self, index: int) -> None:
        self._index = max(0, min(index, len(self._steps) - 1))
        self.query_one("#tutorial", Static).update(tutorial_page(self._steps, self._index))

    def action_next(self) -> None:
        if self._index == len(self._steps) - 1:
            back = binding_keys(TutorialScreen)["back"]
            self.notify(f"End of the tour. Press {back} to go back.")
            return
        self._show(self._index + 1)

    def action_previous(self) -> None:
        self._show(self._index - 1)

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen(self))

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()


class TextInspectorScreen(Screen):
    """Inert text from the existing status snapshot, not a mutation surface."""

    HELP_TITLE = "Inspector"
    BINDINGS = [
        Binding("?", "help", "Help"),
        Binding("h,escape", "back", "Back"),
        Binding("left", "back", "Back", show=False, priority=True),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, text: str) -> None:
        super().__init__()
        self._text = text

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(Static(self._text, id="inspector", markup=False))
        yield Footer()

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen(self))

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()


class HelpScreen(TextInspectorScreen, inherit_bindings=False):
    """Keys for the screen beneath it; offers no further help of its own."""

    HELP_TITLE = "Help"
    BINDINGS = [
        Binding("h,escape", "back", "Back"),
        Binding("left", "back", "Back", show=False, priority=True),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, screen: Screen) -> None:
        super().__init__(binding_help(screen))


class StatusInspectorScreen(TextInspectorScreen):
    BINDINGS = [Binding("r", "refresh", "Refresh snapshot")]  # plus inherited

    def __init__(self, detail: ChangeSetDetailScreen, view: str) -> None:
        self._detail = detail
        self._view = view
        super().__init__(inspector_text(detail._status, view))

    def action_refresh(self) -> None:
        refreshed = self._detail.action_refresh()
        prefix = "" if refreshed else "Refresh failed; retained old snapshot.\n\n"
        self.query_one("#inspector", Static).update(prefix + inspector_text(self._detail._status, self._view))


class RuntimeScreen(Screen):
    """Read-only snapshot and human signing instructions, no service mutation."""
    HELP_TITLE = "System / signing"
    BINDINGS = [
        Binding("r", "refresh", "Refresh"),
        Binding("?", "help", "Help"),
        Binding("h,escape", "back", "Back"),
        Binding("left", "back", "Back", show=False, priority=True),
        Binding("q", "quit", "Quit"),
    ]

    @staticmethod
    def text() -> str:
        return runtime_text() + (
            "\n\nEvidence: weftmark evidence run CHANGE_SET --kind test --command COMMAND\n"
            "Sylvae: use --producer-id sylvae:run/<id> and sylvae run --run-id <id>.\n"
            "HITL: native review is available without Ephor; governed holds need Ephor + Dash.\n"
            "Sign deliberately from a terminal: weftmark ledger attest LEDGER --principal YOU\n"
            "Check: weftmark ledger verify-attestation LEDGER --principal YOU "
            "--allowed-signers FILE --fingerprint SHA256:PIN\n"
            "Sidecars are not verified merely because they exist. A signature is not test or review evidence."
        )

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(Static(self.text(), id="runtime", markup=False))
        yield Footer()

    def action_refresh(self) -> None:
        self.query_one("#runtime", Static).update(self.text())

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen(self))

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()
