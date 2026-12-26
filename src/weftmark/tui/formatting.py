"""Pure functions turning ChangeSetStatus into terminal-reviewer text. No
Textual dependency — kept testable and reusable independent of rendering."""

from __future__ import annotations

from datetime import datetime, timezone

from weftmark.application.status import ChangeSetStatus

_TERMINAL_LIFECYCLE_STATES = frozenset({"merged", "closed", "abandoned"})
_NOT_UNREADY_READINESS = frozenset({"ready", "ready_with_follow_up"})


def attention_rank(status: ChangeSetStatus) -> int:
    """Lower sorts first: blocked, then not-ready, then ready, then terminal.

    A Change Set in a terminal lifecycle state (merged/closed/abandoned) has
    no further review to give it, so it always sorts after live work — even
    if it still carries scope collisions or a non-ready readiness, both of
    which are moot once the Change Set is done. ``ready_with_follow_up`` is
    treated the same as ``ready`` here, matching how
    ``kanban_projection._lane_for`` classifies that same readiness value.
    """

    if status.lifecycle_state in _TERMINAL_LIFECYCLE_STATES:
        return 3
    if status.scope_collisions:
        return 0
    if status.readiness not in _NOT_UNREADY_READINESS:
        return 1
    return 2


def sort_statuses(
    statuses: tuple[ChangeSetStatus, ...],
) -> tuple[ChangeSetStatus, ...]:
    return tuple(
        sorted(statuses, key=lambda status: (attention_rank(status), status.id))
    )


def evidence_summary(status: ChangeSetStatus) -> str:
    text = f"{status.current_evidence_count}/{status.evidence_count}"
    if status.failed_evidence_count:
        text += f" ({status.failed_evidence_count} failed)"
    return text


def blockers_text(status: ChangeSetStatus) -> tuple[str, ...]:
    return tuple(
        f"blocked by claim {collision.claim_id} "
        f"({collision.competing_change_set_id}) on {collision.owned_scope.canonical}"
        for collision in status.scope_collisions
    )


def snapshot_label(status: ChangeSetStatus, *, now: datetime | None = None) -> str:
    observed = status.observed_at
    if observed.tzinfo is None:
        return f"Observed at: {observed.isoformat()} (timezone unknown; age unavailable). Not live state."
    age = int(((now or datetime.now(timezone.utc)) - observed).total_seconds())
    age_text = f"{age}s ago" if age >= 0 else "future timestamp; age unknown"
    return f"Observed at: {observed.isoformat()} ({age_text}). Snapshot only; not live state."


def detail_text(status: ChangeSetStatus) -> str:
    lines = [
        f"{status.id} — {status.goal}",
        f"state: {status.lifecycle_state}    readiness: {status.readiness}",
        f"branch: {status.branch}",
        f"head: {status.observed_head_sha} ({status.observed_at.isoformat()})",
        "",
        (
            f"evidence: {evidence_summary(status)}"
            f", obsolete {status.obsolete_evidence_count}"
            f", unavailable {status.unavailable_evidence_count}"
        ),
    ]
    if status.dirty_paths:
        lines.append(f"dirty paths: {len(status.dirty_paths)}")
    lines.extend(
        [
            (
                f"review: {status.latest_review_outcome} "
                f"({'current' if status.latest_review_is_current else 'stale'})"
                if status.latest_review_id
                else "review: none"
            ),
            (
                f"handoff: {status.latest_handoff_id} "
                f"({'current' if status.latest_handoff_is_current else 'stale'})"
                if status.latest_handoff_id
                else "handoff: none"
            ),
        ]
    )
    blockers = blockers_text(status)
    if blockers:
        lines.append("")
        lines.append("blockers:")
        lines.extend(f"  {line}" for line in blockers)
    return snapshot_label(status) + "\n\n" + "\n".join(lines)


def inspector_text(status: ChangeSetStatus, view: str) -> str:
    """Only observed status facts; never invent unavailable review/forge data."""
    lines = [f"{view.capitalize()} for {status.id}", snapshot_label(status), ""]
    if view == "evidence":
        for evidence in status.evidence_refs:
            lines.extend((f"{evidence.id}: {evidence.kind} ({evidence.state})",
                          f"Producer: {evidence.producer_kind} / {evidence.producer_id}"))
            lines.extend(f"Artifact: {artifact}" for artifact in evidence.artifacts)
        if not status.evidence_refs:
            lines.append("No evidence references available in this status snapshot.")
    elif view in ("review", "handoff"):
        identifier = getattr(status, f"latest_{view}_id")
        if identifier is None:
            lines.append(f"No {view} recorded.")
        else:
            lines.extend((f"ID: {identifier}",
                          f"Head: {getattr(status, f'latest_{view}_head_sha')}",
                          f"Snapshot binding: {'current at observation' if getattr(status, f'latest_{view}_is_current') else 'stale at observation'}"))
            if view == "review":
                lines.append(f"Outcome: {status.latest_review_outcome or 'unknown'}")
            lines.append("Full record is not included in this status snapshot.")
    elif view == "git":
        lines.extend((f"Branch: {status.branch}", f"Observed head: {status.observed_head_sha}",
                      f"Observed at: {status.observed_at.isoformat()}"))
        lines.extend(f"Dirty path: {path}" for path in status.dirty_paths)
        if not status.dirty_paths:
            lines.append("No dirty paths observed.")
        lines.append("Base revision and forge state are not included in this snapshot.")
    else:
        raise ValueError(f"Unknown inspector: {view}")
    return "\n".join(lines)


# Placeholders name binding *actions*; the screen fills them from its binding
# tables, so a rebind changes the tour instead of leaving it advertising a key
# the dispatcher no longer has.
_TUTORIAL_STEPS: tuple[tuple[str, str], ...] = (
    (
        "What this reviewer shows",
        "WeftMark records why work exists, what it may touch, and what proves it\n"
        "is ready. This reviewer only reads those records: nothing here changes\n"
        "the ledger, Git or a forge. Every change below is a weftmark CLI command\n"
        "you run in a terminal.",
    ),
    (
        "Change Sets",
        "A Change Set binds a goal, a base commit, a branch and declared scopes\n"
        "(file:src/** or a contract such as contract:api-v1). Create one:\n"
        "\n"
        "  weftmark changeset create my-change --goal \"Add feature X\" --scope file:src/**\n"
        "\n"
        "Then press {refresh} in the list to reload, and {select} to open a row.",
    ),
    (
        "Evidence",
        "Evidence is a command result bound to the exact Git head it ran on.\n"
        "Commit first, then record it:\n"
        "\n"
        "  weftmark changeset refresh my-change\n"
        "  weftmark evidence run my-change --kind test --command pytest -q\n"
        "\n"
        "A new commit makes earlier evidence stale. In a Change Set,\n"
        "press {evidence} to inspect its evidence.",
    ),
    (
        "Review",
        "A review computes readiness from current evidence. \"ready\" means the\n"
        "declared evidence policy is satisfied, not that a person approved:\n"
        "\n"
        "  weftmark review create my-change --require test\n"
        "\n"
        "In a Change Set, press {review} to see the latest review and whether it\n"
        "still matches the observed head.",
    ),
    (
        "Lifecycle and handoff",
        "Move a reviewed Change Set through its lifecycle, and leave a handoff\n"
        "for whoever continues (it needs a clean worktree):\n"
        "\n"
        "  weftmark changeset transition my-change review\n"
        "  weftmark handoff create my-change --task \"Add feature X\" --next \"Merge after CI\"\n"
        "\n"
        "Press {handoff} for the handoff and {git} for the Git observation.",
    ),
    (
        "Tasks and claims",
        "For planned work, a task records intent and a claim leases its scopes so\n"
        "collisions are visible before anyone edits:\n"
        "\n"
        "  weftmark task create my-task --title \"Feature X\" --why \"...\" --what \"...\" --scope file:src/**\n"
        "  weftmark task claim my-task\n"
        "  weftmark task complete my-task --reason \"merged and verified\"\n"
        "\n"
        "Work merged without a claim is closed with weftmark task reconcile.",
    ),
    (
        "Where to go next",
        "Press {help} on any screen for its keys, {system} for runtime and signing\n"
        "facts. weftmark --help lists every command; docs/QUICKSTART.md walks\n"
        "through the same loop in a scratch repository.",
    ),
)


def tutorial_steps(keys: dict[str, str]) -> tuple[tuple[str, str], ...]:
    """Tutorial pages with key names taken from the live binding tables."""
    return tuple((title, body.format_map(keys)) for title, body in _TUTORIAL_STEPS)


def tutorial_page(steps: tuple[tuple[str, str], ...], index: int) -> str:
    title, body = steps[index]
    return f"Guided tour {index + 1}/{len(steps)}: {title}\n\n{body}"
