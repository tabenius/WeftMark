"""The read-only screens: Change Set list, detail view, help, and tutorial."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll, Horizontal, Container
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static, Button, Label
from textual.reactive import reactive

from weftmark.application.status import ChangeSetStatus
from weftmark.tui.data import TuiError
from weftmark.tui.formatting import detail_text, evidence_summary, sort_statuses
from weftmark.adapters.runtime_status import runtime_text


class ChangeSetListScreen(Screen):
    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
        Binding("l", "select", "Open", show=True),
        Binding("r", "refresh", "Refresh", show=True),
        Binding("s", "system", "System / signing", show=True),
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
        yield Static("No Change Sets in this workspace. Run `weftmark changeset create ...` to start.", id="empty-message")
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
            status = self.app.reload_status()
        except TuiError as error:
            self.notify(str(error), severity="error")
            return
        self.set_statuses(status.change_sets)

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen())

    def action_quit(self) -> None:
        self.app.exit()

    def action_system(self) -> None:
        self.app.push_screen(RuntimeScreen())

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        status = self._by_id.get(str(event.row_key.value))
        if status is None:
            self.notify("Selected Change Set is no longer available.", severity="warning")
            return
        self.app.push_screen(ChangeSetDetailScreen(status))


class ChangeSetDetailScreen(Screen):
    BINDINGS = [
        Binding("h", "back", "Back", show=True),
        Binding("escape", "back", "Back", show=False),
        Binding("s", "system", "System / signing", show=True),
        Binding("e", "evidence", "Evidence", show=True),
        Binding("w", "review", "Review", show=True),
        Binding("d", "handoff", "Handoff", show=True),
        Binding("g", "git", "Git Observation", show=True),
        Binding("?", "help", "Help", show=True),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self, status: ChangeSetStatus) -> None:
        super().__init__()
        self._status = status

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(Static(detail_text(self._status), id="detail", markup=True))
        yield Footer()

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen())

    def action_system(self) -> None:
        self.app.push_screen(RuntimeScreen())

    def action_evidence(self) -> None:
        self.app.push_screen(EvidenceDetailScreen(self._status))

    def action_review(self) -> None:
        self.app.push_screen(ReviewDetailScreen(self._status))

    def action_handoff(self) -> None:
        self.app.push_screen(HandoffDetailScreen(self._status))

    def action_git(self) -> None:
        self.app.push_screen(GitDetailScreen(self._status))

    def action_quit(self) -> None:
        self.app.exit()


class EvidenceDetailScreen(Screen):
    BINDINGS = [
        Binding("h", "back", "Back", show=True),
        Binding("escape", "back", "Back", show=False),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self, status: ChangeSetStatus) -> None:
        super().__init__()
        self._status = status

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(Static(self._format_evidence(), id="evidence-detail", markup=True))
        yield Footer()

    def _format_evidence(self) -> str:
        lines = [f"# Evidence for {self._status.id}", ""]
        for ev in self._status.evidence:
            state = ev.get("state", "unknown")
            kind = ev.get("kind", "test")
            producer = ev.get("producer", "unknown")
            result = ev.get("result", {})
            outcome = result.get("outcome", "unknown")
            lines.append(f"## {kind.upper()} ({state})")
            lines.append(f"Producer: {producer}")
            if outcome != "unknown":
                lines.append(f"Outcome: {outcome}")
            if "details" in result:
                lines.append(f"Details: {result['details']}")
            if "command" in result:
                lines.append(f"Command: `{result['command']}`")
            lines.append("")
        return "\n".join(lines)

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()


class ReviewDetailScreen(Screen):
    BINDINGS = [
        Binding("h", "back", "Back", show=True),
        Binding("escape", "back", "Back", show=False),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self, status: ChangeSetStatus) -> None:
        super().__init__()
        self._status = status

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(Static(self._format_review(), id="review-detail", markup=True))
        yield Footer()

    def _format_review(self) -> str:
        if not self._status.review:
            return f"# Review for {self._status.id}\n\nNo review recorded yet.\n\nRun: `weftmark review create {self._status.id} --author YOU --require test`"
        r = self._status.review
        lines = [f"# Review for {self._status.id}", ""]
        lines.append(f"**Outcome:** {r.get('outcome', 'unknown')}")
        lines.append(f"**Author:** {r.get('author', 'unknown')}")
        lines.append(f"**Created:** {r.get('created_at', 'unknown')}")
        if r.get("required"):
            lines.append(f"\n**Required evidence:** {', '.join(r['required'])}")
        if r.get("optional"):
            lines.append(f"**Optional evidence:** {', '.join(r['optional'])}")
        if r.get("semantic_change"):
            lines.append(f"\n**Semantic changes:** {', '.join(r['semantic_change'])}")
        if r.get("unresolved"):
            lines.append(f"\n**Unresolved:** {', '.join(r['unresolved'])}")
        if r.get("next_action"):
            lines.append(f"\n**Next action:** {r['next_action']}")
        if r.get("next_actor"):
            lines.append(f"**Next actor:** {r['next_actor']}")
        return "\n".join(lines)

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()


class HandoffDetailScreen(Screen):
    BINDINGS = [
        Binding("h", "back", "Back", show=True),
        Binding("escape", "back", "Back", show=False),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self, status: ChangeSetStatus) -> None:
        super().__init__()
        self._status = status

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(Static(self._format_handoff(), id="handoff-detail", markup=True))
        yield Footer()

    def _format_handoff(self) -> str:
        if not self._status.handoff:
            return f"# Handoff for {self._status.id}\n\nNo handoff recorded yet.\n\nRun: `weftmark handoff create {self._status.id} --task \"...\" --next \"...\"`"
        h = self._status.handoff
        lines = [f"# Handoff for {self._status.id}", ""]
        lines.append(f"**Task:** {h.get('task', 'unknown')}")
        lines.append(f"**Next action:** {h.get('next_action', 'unknown')}")
        lines.append(f"**Created by:** {h.get('created_by', 'unknown')}")
        if h.get("receiver"):
            lines.append(f"**Receiver:** {h['receiver']}")
        if h.get("known_failures"):
            lines.append(f"\n**Known failures:** {', '.join(h['known_failures'])}")
        if h.get("supersedes"):
            lines.append(f"**Supersedes:** {h['supersedes']}")
        lines.append(f"\n**Created at:** {h.get('created_at', 'unknown')}")
        return "\n".join(lines)

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()


class GitDetailScreen(Screen):
    BINDINGS = [
        Binding("h", "back", "Back", show=True),
        Binding("escape", "back", "Back", show=False),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self, status: ChangeSetStatus) -> None:
        super().__init__()
        self._status = status

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(Static(self._format_git(), id="git-detail", markup=True))
        yield Footer()

    def _format_git(self) -> str:
        lines = [f"# Git Observation for {self._status.id}", ""]
        lines.append(f"**Base SHA:** `{self._status.base_sha}`")
        lines.append(f"**Head SHA:** `{self._status.head_sha}`")
        lines.append(f"**Branch:** {self._status.branch}")
        if self._status.dirty_paths:
            lines.append(f"\n**Dirty paths:**")
            for p in self._status.dirty_paths:
                lines.append(f"  - {p}")
        else:
            lines.append("\n**Dirty paths:** (none)")
        if self._status.forge:
            lines.append(f"\n**Forge:** {self._status.forge.get('provider', 'unknown')}")
            if self._status.forge.get("change_request"):
                cr = self._status.forge["change_request"]
                lines.append(f"  **Change Request:** #{cr.get('external_id', '?')} ({cr.get('state', '?')})")
                lines.append(f"  **Title:** {cr.get('title', '?')}")
                if cr.get("web_url"):
                    lines.append(f"  **URL:** {cr['web_url']}")
        return "\n".join(lines)

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()


class RuntimeScreen(Screen):
    """Read-only snapshot and human signing instructions, no service mutation."""
    BINDINGS = [Binding("r", "refresh", "Refresh"), Binding("h,escape", "back", "Back"),
                Binding("q", "quit", "Quit")]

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

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()


class HelpScreen(Screen):
    """Context-sensitive help screen."""
    BINDINGS = [
        Binding("h,escape", "back", "Back", show=True),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(self, context: str = "list") -> None:
        super().__init__()
        self._context = context

    def compose(self) -> ComposeResult:
        yield Header()
        yield VerticalScroll(Static(self._help_text(), id="help", markup=True))
        yield Footer()

    def _help_text(self) -> str:
        base = """# WeftMark TUI Help

## Global Keys
- **q** — Quit
- **?** — This help screen
- **s** — System / signing reference

## Change Set List Screen
- **j/k** — Navigate up/down
- **l/Enter** — Open selected Change Set
- **r** — Refresh from ledger

## Change Set Detail Screen
- **e** — Evidence detail
- **w** — Review detail
- **d** — Handoff detail
- **g** — Git observation detail
- **h/Escape** — Back to list
"""
        if self._context == "detail":
            return base
        return base

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()


class TutorialScreen(Screen):
    """Interactive quickstart tutorial."""
    BINDINGS = [
        Binding("n", "next", "Next", show=True),
        Binding("p", "prev", "Previous", show=True),
        Binding("h,escape", "back", "Back", show=True),
        Binding("q", "quit", "Quit", show=True),
    ]

    STEPS = [
        ("Welcome", 
         "# Welcome to WeftMark TUI\n\n"
         "This interactive tutorial will walk you through the core workflow:\n"
         "1. Create a Change Set\n"
         "2. Run evidence\n"
         "3. Create a review\n"
         "4. Record a handoff\n\n"
         "Press **n** to continue, **p** to go back."),
        ("Change Sets",
         "# Step 1: Change Sets\n\n"
         "A **Change Set** binds:\n"
         "- A **goal** (what you're trying to achieve)\n"
         "- **Scopes** (file patterns like `file:src/**` or semantic like `contract:api-v1`)\n"
         "- A **base Git revision** (the clean HEAD you started from)\n\n"
         "Create one from CLI:\n"
         "`weftmark changeset create my-cs --goal \"Add feature X\" --scope \"file:src/**\"`\n\n"
         "In the TUI, press **l** on a row to open its detail view."),
        ("Evidence",
         "# Step 2: Evidence\n\n"
         "Evidence proves the work matches the goal. Run checks bound to the exact HEAD:\n\n"
         "`weftmark evidence run my-cs --kind test --command pytest tests/`\n\n"
         "Evidence kinds: test, build, security, deploy, docs, lint, custom.\n\n"
         "In the detail view, press **e** to see all evidence for a Change Set."),
        ("Review",
         "# Step 3: Review\n\n"
         "A **Review** evaluates readiness. It records:\n"
         "- Which evidence was required/optional\n"
         - Who reviewed and when\n"
         - The outcome (ready/stale/blocked)\n"
         - Unresolved issues and next action\n\n"
         "Create one:\n"
         "`weftmark review create my-cs --author YOU --require test`\n\n"
         "In the detail view, press **w** to see the review."),
        ("Handoff",
         "# Step 4: Handoff\n\n"
         "A **Handoff** captures continuity for the next person:\n"
         "- Current task description\n"
         "- Next concrete action\n"
         "- Known failures/uncertainties\n"
         "- Who should receive it\n\n"
         "Create one:\n"
         "`weftmark handoff create my-cs --task \"Implement feature X\" --next \"Run integration tests\" --receiver teammate`\n\n"
         "In the detail view, press **d** to see the handoff."),
        ("Git & Forge",
         "# Step 5: Git & Forge Observation\n\n"
         "WeftMark observes:\n"
         "- Local: base/head SHA, branch, dirty paths\n"
         "- Forge (GitHub/GitLab/etc): PR state, checks, reviews, changed files\n\n"
         "These are **observations**, not authorities. They inform review but don't replace it.\n\n"
         "In the detail view, press **g** to see Git/forge state."),
        ("Claims & Locks",
         "# Step 6: Claims (Work Authority)\n\n"
         "A **Claim** grants scoped, time-limited work authority:\n\n"
         "`weftmark claim acquire my-cs --agent you --lease-seconds 1800`\n\n"
         "Claims are recorded in the ledger. Overlapping scopes on the same Change Set conflict.\n\n"
         "Use `weftmark status` to see active claims."),
        ("Next Steps",
         "# Next Steps\n\n"
         "You now know the core loop:\n"
         "1. **changeset create** — declare intent & scope\n"
         "2. **evidence run** — produce commit-bound proof\n"
         "3. **review create** — evaluate readiness\n"
         "4. **handoff create** — pass continuity\n"
         "5. **claim acquire** — take work authority\n\n"
         "Explore:\n"
         "- `weftmark --help` for all commands\n"
         "- `weftmark tui` for this reviewer\n"
         "- `weftmark system` for runtime/signing reference\n\n"
         "The ledger is append-only. Nothing is ever rewritten — only new records added."),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._step = 0

    def compose(self) -> ComposeResult:
        yield Header()
        with Container(id="tutorial-container"):
            yield Static(self.STEPS[self._step][1], id="tutorial-content", markup=True)
            with Horizontal(id="tutorial-nav"):
                yield Button("← Previous", id="prev-btn", disabled=self._step == 0)
                yield Static(f"Step {self._step + 1} of {len(self.STEPS)}", id="step-indicator")
                yield Button("Next →", id="next-btn", disabled=self._step == len(self.STEPS) - 1)
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "next-btn":
            self.action_next()
        elif event.button.id == "prev-btn":
            self.action_prev()

    def action_next(self) -> None:
        if self._step < len(self.STEPS) - 1:
            self._step += 1
            self._update_display()

    def action_prev(self) -> None:
        if self._step > 0:
            self._step -= 1
            self._update_display()

    def _update_display(self) -> None:
        content = self.query_one("#tutorial-content", Static)
        content.update(self.STEPS[self._step][1])
        self.query_one("#step-indicator", Static).update(f"Step {self._step + 1} of {len(self.STEPS)}")
        self.query_one("#prev-btn", Button).disabled = self._step == 0
        self.query_one("#next-btn", Button).disabled = self._step == len(self.STEPS) - 1
        self.query_one("Header").subtitle = self.STEPS[self._step][0]

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()


def make_help_screen(context: str = "list") -> HelpScreen:
    """Factory for context-sensitive help."""
    return HelpScreen(context)