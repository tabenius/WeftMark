"""Close native tasks whose work merged outside the native claim flow.

`task complete` closes work that was claimed through `task claim`. Work that was
done on a Change Set created directly (before native claims existed, or by
hand) can never be claimed retroactively without recording a false history.
Reconciliation closes such a task against the same durable proof completion
requires, minus the claim it never had:

- the task is in progress and has no native work binding at all;
- the named Change Set is merged in the ledger, and Git shows its recorded head
  is an ancestor of the target ref (the ledger transition alone is not proof);
- the latest review of that Change Set is releasable at that exact head;
- a task scope overlaps a Change Set scope (the same rule claims use).

It records a `task_reconciliation` entry naming that proof, then the `done`
task state. Nothing claims the work was claimed; status reports the link as
`reconciled`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from weftmark.application.ledger import LedgerService
from weftmark.application.ports.git import GitPort
from weftmark.application.ports.ledger import (
    LEDGER_GENESIS_DIGEST,
    LedgerEntry,
    LedgerHeadChanged,
)
from weftmark.application.task_completion import (
    TaskCompletionError,
    current_releasable_review,
)
from weftmark.application.tasks import task_from_payload, task_to_payload
from weftmark.application.workspace import binding_from_payload
from weftmark.domain.changeset import ChangeSetState
from weftmark.domain.lock import scopes_overlap
from weftmark.domain.scope import Scope
from weftmark.domain.task import TaskError, TaskIntent, TaskState

RECONCILIATION_KIND = "task_reconciliation"


class TaskReconciliationError(ValueError):
    """Raised when durable proof does not permit reconciling a native task."""


@dataclass(frozen=True, slots=True)
class TaskReconciliationResult:
    task: TaskIntent
    change_set_id: str
    head_sha: str
    review_id: str
    target_ref: str
    target_sha: str
    reconciled: bool


class TaskReconciliationService:
    """Close an unclaimed native task against merged, reviewed, Git-verified work."""

    def __init__(self, ledger: LedgerService, git: GitPort) -> None:
        self._ledger = ledger
        self._git = git

    def reconcile(
        self,
        task_id: str,
        *,
        change_set_id: str,
        target_ref: str,
        actor_id: str,
        reason: str,
        reconciled_at: datetime,
    ) -> TaskReconciliationResult:
        for name, value in (
            ("task id", task_id),
            ("change set id", change_set_id),
            ("target ref", target_ref),
            ("actor", actor_id),
            ("reason", reason),
        ):
            if not value or not value.strip():
                raise TaskReconciliationError(f"{name} must not be empty")
        if reconciled_at.tzinfo is None or reconciled_at.utcoffset() is None:
            raise TaskReconciliationError("reconciled_at must include a timezone")
        intent = {
            "change_set_id": change_set_id,
            "target_ref": target_ref,
            "actor_id": actor_id,
            "reason": reason,
        }

        for _ in range(8):
            entries = self._ledger.snapshot()
            task = _task(_latest(entries, "task", task_id, "Task not found"), task_id)
            recorded = _latest_or_none(entries, RECONCILIATION_KIND, task_id)

            if task.state is TaskState.DONE:
                if recorded is None:
                    raise TaskReconciliationError(
                        "task is already done without a reconciliation; nothing to reconcile"
                    )
                _require_same_intent(recorded.payload, intent)
                _require_done_by(task, actor_id=actor_id, reason=reason)
                return _result(task, recorded.payload, reconciled=False)

            if task.state is not TaskState.IN_PROGRESS:
                raise TaskReconciliationError(
                    f"only an in-progress task can be reconciled, not {task.state.value}"
                )
            if _latest_or_none(entries, "task_work_claim", task.id) is not None:
                raise TaskReconciliationError(
                    "task has a native work binding; use `weftmark task complete` instead"
                )

            done: TaskIntent | None = None
            if recorded is None:
                kind = RECONCILIATION_KIND
                body = self._proof(
                    entries, task, intent=intent, reconciled_at=reconciled_at
                )
            else:
                # Retry after the proof was recorded but before the task moved.
                _require_same_intent(recorded.payload, intent)
                try:
                    done = task.transition(
                        TaskState.DONE,
                        actor_id=actor_id,
                        rationale=reason,
                        occurred_at=reconciled_at,
                    )
                except TaskError as error:
                    raise TaskReconciliationError(str(error)) from error
                kind, body = "task", task_to_payload(done)

            expected = entries[-1].digest if entries else LEDGER_GENESIS_DIGEST
            try:
                self._ledger.record_if_head(
                    kind=kind,
                    entity_id=task_id,
                    payload=body,
                    recorded_at=reconciled_at,
                    expected_digest=expected,
                )
            except LedgerHeadChanged:
                continue
            if done is not None:
                return _result(done, recorded.payload, reconciled=True)
        raise TaskReconciliationError(
            "ledger remained busy while reconciling; retry is safe"
        )

    def _proof(
        self,
        entries: tuple[LedgerEntry, ...],
        task: TaskIntent,
        *,
        intent: Mapping[str, str],
        reconciled_at: datetime,
    ) -> dict[str, Any]:
        change_set_id = intent["change_set_id"]
        target_ref = intent["target_ref"]
        try:
            binding = binding_from_payload(
                _latest(entries, "changeset", change_set_id, "Change Set not found").payload
            )
        except ValueError as error:
            raise TaskReconciliationError(str(error)) from error
        if binding.change_set.state is not ChangeSetState.MERGED:
            raise TaskReconciliationError(
                "the Change Set must be transitioned to merged before reconciliation"
            )
        shared = sorted(
            {
                task_scope
                for task_scope in task.scopes
                for change_scope in binding.change_set.scopes
                if scopes_overlap(Scope.parse(task_scope), Scope.parse(change_scope))
            }
        )
        if not shared:
            raise TaskReconciliationError(
                "task and Change Set scopes do not overlap; refusing to link unrelated work"
            )
        head = binding.latest.head_sha
        try:
            target_sha = str(self._git.resolve_ref(target_ref).target)
            merged = self._git.is_ancestor(head, target_sha)
        except (RuntimeError, ValueError) as error:  # port and adapter Git errors
            raise TaskReconciliationError(
                f"could not verify the merge in Git: {error}"
            ) from error
        if not merged:
            raise TaskReconciliationError(
                f"Change Set head {head} is not merged into {target_ref}"
            )
        reviews = tuple(
            entry.payload
            for entry in entries
            if entry.kind == "review"
            and entry.payload.get("change_set_id") == change_set_id
        )
        try:
            review = current_releasable_review(
                reviews,
                change_set_id=change_set_id,
                head_sha=head,
                action="reconciliation",
            )
        except TaskCompletionError as error:
            raise TaskReconciliationError(str(error)) from error
        if reconciled_at < max(
            task.updated_at,
            binding.change_set.updated_at,
            datetime.fromisoformat(str(review["decision"]["created_at"])),
        ):
            raise TaskReconciliationError(
                "reconciliation time predates required durable proof"
            )
        return {
            "schema_version": 1,
            "task_id": task.id,
            **intent,
            "head_sha": head,
            "review_id": str(review["decision"]["id"]),
            "target_sha": target_sha,
            "shared_scopes": shared,
            "reconciled_at": reconciled_at.isoformat(),
        }


def task_reconciliation_result_to_payload(
    result: TaskReconciliationResult,
) -> dict[str, Any]:
    return {
        "task": task_to_payload(result.task),
        "task_id": result.task.id,
        "change_set_id": result.change_set_id,
        "head_sha": result.head_sha,
        "review_id": result.review_id,
        "target_ref": result.target_ref,
        "target_sha": result.target_sha,
        "reconciled": result.reconciled,
    }


def _result(
    task: TaskIntent, payload: Mapping[str, Any], *, reconciled: bool
) -> TaskReconciliationResult:
    return TaskReconciliationResult(
        task,
        str(payload["change_set_id"]),
        str(payload["head_sha"]),
        str(payload["review_id"]),
        str(payload["target_ref"]),
        str(payload["target_sha"]),
        reconciled,
    )


def _require_same_intent(
    payload: Mapping[str, Any], intent: Mapping[str, str]
) -> None:
    if any(payload.get(key) != value for key, value in intent.items()):
        raise TaskReconciliationError(
            "task was already reconciled with a different intent"
        )


def _require_done_by(task: TaskIntent, *, actor_id: str, reason: str) -> None:
    event = task.state_events[-1] if task.state_events else None
    if (
        event is None
        or event.state is not TaskState.DONE
        or event.actor_id != actor_id
        or event.rationale != reason
    ):
        raise TaskReconciliationError(
            "task was closed by a different transition than its reconciliation"
        )


def _task(entry: LedgerEntry, task_id: str) -> TaskIntent:
    try:
        task = task_from_payload(entry.payload)
    except ValueError as error:
        raise TaskReconciliationError(str(error)) from error
    if task.id != task_id:
        raise TaskReconciliationError("stored Task Intent identity mismatch")
    return task


def _latest_or_none(
    entries: tuple[LedgerEntry, ...], kind: str, entity_id: str
) -> LedgerEntry | None:
    return next(
        (
            entry
            for entry in reversed(entries)
            if entry.kind == kind and entry.entity_id == entity_id
        ),
        None,
    )


def _latest(
    entries: tuple[LedgerEntry, ...], kind: str, entity_id: str, missing: str
) -> LedgerEntry:
    entry = _latest_or_none(entries, kind, entity_id)
    if entry is None:
        raise TaskReconciliationError(f"{missing}: {entity_id}")
    return entry
