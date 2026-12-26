from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from weftmark.adapters.git_local import LocalGit
from weftmark.adapters.jsonl_ledger import JsonlLedger
from weftmark.application.claims import ClaimService
from weftmark.application.evidence_runner import CommandEvidenceRequest
from weftmark.application.ledger import LedgerService
from weftmark.application.lifecycle import LifecycleService
from weftmark.application.local_workflow import LocalWorkflowService
from weftmark.application.status import StatusService, status_to_payload
from weftmark.application.task_claims import TaskClaimService
from weftmark.application.task_planning import TaskPlanningService
from weftmark.application.task_reconciliation import (
    RECONCILIATION_KIND,
    TaskReconciliationError,
    TaskReconciliationService,
)
from weftmark.application.tasks import TaskService, task_to_payload
from weftmark.application.workspace import WorkspaceService
from weftmark.domain.changeset import ChangeSetState
from weftmark.domain.evidence import EvidenceKind, EvidenceProducer, ProducerKind
from weftmark.domain.scope import Scope
from weftmark.domain.task import TaskIntent, TaskPriority, TaskState


NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
REASON = "merged as PR #1 before native claims"


def git(path: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(path), *args),
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class Fixture:
    def __init__(self, repo: Path) -> None:
        git(repo, "init", "--initial-branch=main")
        git(repo, "config", "user.name", "WeftMark Tests")
        git(repo, "config", "user.email", "weftmark@example.invalid")
        (repo / "README.md").write_text("base\n", encoding="utf-8")
        git(repo, "add", "README.md")
        git(repo, "commit", "-m", "base")
        self.repo = repo
        self.ledger = LedgerService(
            JsonlLedger(repo / ".git" / "weftmark" / "ledger.jsonl")
        )
        self.local_git = LocalGit(repo)
        self.workspace = WorkspaceService(self.local_git, self.ledger)
        self.claims = ClaimService(self.workspace, self.ledger)
        self.tasks = TaskService(self.ledger)
        self.workflow = LocalWorkflowService(
            self.workspace,
            self.ledger,
            EvidenceProducer(ProducerKind.WORKER, "tests"),
        )
        self.lifecycle = LifecycleService(self.workspace, self.workflow)
        self.service = TaskReconciliationService(self.ledger, self.local_git)

    def task(
        self,
        task_id: str = "legacy-work",
        *,
        scope: str = "file:src/**",
        state: TaskState = TaskState.IN_PROGRESS,
    ) -> None:
        self.tasks.create(
            TaskIntent.create(
                id=task_id,
                title="Legacy work",
                why="work merged before native claims existed",
                what="close it against its real merge",
                roi_note=None,
                priority=TaskPriority.P1,
                state=TaskState.TODO,
                scopes=(Scope.parse(scope),),
                created_at=NOW,
            )
        )
        if state is TaskState.TODO:
            return
        started = self.tasks.transition(
            task_id,
            state=TaskState.IN_PROGRESS,
            actor_id="worker",
            rationale="started before native claims",
            occurred_at=NOW,
        )
        if state is TaskState.DONE:
            # Closed by some other path, without a reconciliation record.
            done = started.transition(
                TaskState.DONE, actor_id="worker", rationale="closed", occurred_at=NOW
            )
            self.ledger.record(
                kind="task",
                entity_id=task_id,
                payload=task_to_payload(done),
                recorded_at=NOW,
            )

    def change_set(
        self,
        change_set_id: str = "legacy-cs",
        *,
        scope: str = "file:src/app.py",
        review: bool = True,
        merge: bool = True,
    ) -> None:
        self.workspace.create_change_set(
            id=change_set_id,
            goal="legacy work",
            base_revision="HEAD",
            scopes=(Scope.parse(scope),),
            created_at=NOW + timedelta(seconds=1),
        )
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "app.py").write_text(f"{change_set_id}\n", encoding="utf-8")
        git(self.repo, "add", "src/app.py")
        git(self.repo, "commit", "-m", change_set_id)
        self.workspace.refresh_change_set(
            change_set_id, observed_at=NOW + timedelta(seconds=2)
        )
        if not review:
            return
        self.workflow.run_evidence(
            change_set_id,
            CommandEvidenceRequest(
                id=f"{change_set_id}-ev",
                kind=EvidenceKind.TEST,
                argv=(sys.executable, "-c", "pass"),
                cwd=str(self.repo),
            ),
            observed_at=NOW + timedelta(seconds=3),
        )
        self.workflow.review(
            change_set_id,
            decision_id=f"{change_set_id}-review",
            author_id="reviewer",
            required_kinds=(EvidenceKind.TEST,),
            decided_at=NOW + timedelta(seconds=4),
        )
        if not merge:
            return
        for offset, state in ((5, ChangeSetState.REVIEW), (6, ChangeSetState.MERGED)):
            self.lifecycle.transition(
                change_set_id,
                state=state,
                transitioned_at=NOW + timedelta(seconds=offset),
            )

    def reconcile(self, **overrides):
        values = {
            "change_set_id": "legacy-cs",
            "target_ref": "main",
            "actor_id": "operator",
            "reason": REASON,
            "reconciled_at": NOW + timedelta(seconds=10),
        }
        values.update(overrides)
        task_id = values.pop("task_id", "legacy-work")
        return self.service.reconcile(task_id, **values)


@pytest.fixture
def fx(tmp_path: Path) -> Fixture:
    return Fixture(tmp_path)


def test_reconcile_closes_task_with_proof_and_retry_is_idempotent(fx: Fixture) -> None:
    fx.task()
    fx.change_set()
    head = git(fx.repo, "rev-parse", "HEAD")

    first = fx.reconcile()
    repeated = fx.reconcile(reconciled_at=NOW + timedelta(seconds=20))

    assert first.reconciled is True
    assert first.task.state is TaskState.DONE
    assert (first.head_sha, first.target_sha) == (head, head)
    assert first.review_id == "legacy-cs-review"
    assert repeated.reconciled is False
    assert repeated.target_sha == head
    task = fx.tasks.require("legacy-work")
    assert task.state is TaskState.DONE
    assert task.state_events[-1].actor_id == "operator"
    proof = fx.ledger.latest(kind=RECONCILIATION_KIND, entity_id="legacy-work")
    assert proof is not None
    assert proof.payload["shared_scopes"] == ["file:src/**"]
    assert proof.payload["target_ref"] == "main"
    assert len([e for e in fx.ledger.snapshot() if e.kind == RECONCILIATION_KIND]) == 1


def test_status_reports_reconciled_link_without_claim(fx: Fixture) -> None:
    fx.task()
    fx.change_set()
    fx.reconcile()
    planning = TaskPlanningService(fx.tasks)
    TaskClaimService(planning, fx.tasks, fx.workspace, fx.claims, fx.ledger)

    payload = status_to_payload(
        StatusService(
            fx.workspace, fx.claims, fx.workflow, tasks=fx.tasks, ledger=fx.ledger
        ).summarize(observed_at=NOW + timedelta(seconds=30))
    )

    assert payload["task_change_set_links"] == [
        {
            "task_id": "legacy-work",
            "change_set_id": "legacy-cs",
            "claim_id": None,
            "binding_state": "reconciled",
        }
    ]


def test_reconcile_refuses_task_with_native_work_binding(fx: Fixture) -> None:
    fx.task(state=TaskState.TODO)
    TaskClaimService(
        TaskPlanningService(fx.tasks), fx.tasks, fx.workspace, fx.claims, fx.ledger
    ).claim(
        "legacy-work",
        change_set_id="claimed-cs",
        claim_id="claimed-claim",
        base_revision="HEAD",
        agent_id="worker",
        session_id="session",
        claimed_at=NOW + timedelta(seconds=1),
        lease_seconds=3600,
    )

    with pytest.raises(TaskReconciliationError, match="task complete"):
        fx.reconcile(change_set_id="claimed-cs")


def test_reconcile_refuses_unmerged_change_set(fx: Fixture) -> None:
    fx.task()
    fx.change_set(merge=False)

    with pytest.raises(TaskReconciliationError, match="transitioned to merged"):
        fx.reconcile()
    assert fx.tasks.require("legacy-work").state is TaskState.IN_PROGRESS


def test_reconcile_refuses_head_not_merged_into_target(fx: Fixture) -> None:
    fx.task()
    git(fx.repo, "branch", "release")
    git(fx.repo, "checkout", "-b", "feature")
    fx.change_set()

    with pytest.raises(TaskReconciliationError, match="not merged into release"):
        fx.reconcile(target_ref="release")
    with pytest.raises(TaskReconciliationError, match="could not verify the merge"):
        fx.reconcile(target_ref="no-such-ref")
    assert fx.ledger.latest(kind=RECONCILIATION_KIND, entity_id="legacy-work") is None


def test_reconcile_refuses_unrelated_scopes(fx: Fixture) -> None:
    fx.task(scope="file:docs/**")
    fx.change_set()

    with pytest.raises(TaskReconciliationError, match="do not overlap"):
        fx.reconcile()


def test_reconcile_refuses_when_latest_review_is_not_releasable(fx: Fixture) -> None:
    fx.task()
    fx.change_set()
    # A later review demanding evidence that was never recorded supersedes it.
    fx.workflow.review(
        "legacy-cs",
        decision_id="legacy-cs-rereview",
        author_id="reviewer",
        required_kinds=(EvidenceKind.TEST, EvidenceKind.SECURITY),
        decided_at=NOW + timedelta(seconds=7),
    )

    with pytest.raises(TaskReconciliationError, match="reconciliation requires a releasable"):
        fx.reconcile()
    assert fx.tasks.require("legacy-work").state is TaskState.IN_PROGRESS


def test_reconcile_refuses_task_not_in_progress_and_done_without_proof(
    fx: Fixture,
) -> None:
    fx.task("todo-work", state=TaskState.TODO)
    fx.task("done-work", state=TaskState.DONE)
    fx.change_set()

    with pytest.raises(TaskReconciliationError, match="not todo"):
        fx.reconcile(task_id="todo-work")
    with pytest.raises(TaskReconciliationError, match="already done without"):
        fx.reconcile(task_id="done-work")


def test_reconcile_refuses_changed_intent_and_backdated_time(fx: Fixture) -> None:
    fx.task()
    fx.change_set()

    with pytest.raises(TaskReconciliationError, match="predates"):
        fx.reconcile(reconciled_at=NOW + timedelta(seconds=5))
    fx.reconcile()
    with pytest.raises(TaskReconciliationError, match="different intent"):
        fx.reconcile(reason="another story")
    with pytest.raises(TaskReconciliationError, match="different intent"):
        fx.reconcile(target_ref="HEAD")


def test_reconcile_resumes_after_proof_recorded_before_task_moved(fx: Fixture) -> None:
    fx.task()
    fx.change_set()

    class CrashAfterProof:
        def __init__(self, ledger: LedgerService) -> None:
            self._ledger = ledger

        def snapshot(self):
            return self._ledger.snapshot()

        def record_if_head(self, **kwargs):
            self._ledger.record_if_head(**kwargs)
            raise RuntimeError("interrupted after proof")

    crashing = TaskReconciliationService(CrashAfterProof(fx.ledger), fx.local_git)
    with pytest.raises(RuntimeError, match="interrupted"):
        crashing.reconcile(
            "legacy-work",
            change_set_id="legacy-cs",
            target_ref="main",
            actor_id="operator",
            reason=REASON,
            reconciled_at=NOW + timedelta(seconds=10),
        )
    assert fx.tasks.require("legacy-work").state is TaskState.IN_PROGRESS

    resumed = fx.reconcile(reconciled_at=NOW + timedelta(seconds=11))

    assert resumed.reconciled is True
    assert fx.tasks.require("legacy-work").state is TaskState.DONE
