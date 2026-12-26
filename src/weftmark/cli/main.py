"""First local WeftMark CLI surface."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from weftmark.cli.banner import help_banner
from weftmark.cli.color import color_enabled, paint, status_paint, status_styles
from weftmark.cli.completion import script as completion_script
from weftmark.cli.output import edit_text, json_line, page_text
from weftmark.cli.version import version_payload, version_text
from weftmark.adapters.acp import AcpProviderSpec, AcpRuntimeProxy
from weftmark.adapters.git_local import LocalGit, LocalGitError
from weftmark.adapters.frog import FrogImportError, read_frog_snapshot
from weftmark.adapters.bundle_file import (
    BundleFileError,
    read_bundle,
    write_bundle,
)
from weftmark.adapters.jsonl_ledger import JsonlLedger, JsonlLedgerError
from weftmark.adapters.nostoi import NostoiVerifierError, verify_ledger as verify_with_nostoi
from weftmark.adapters.nostoi import attestation_command
from weftmark.adapters.runtime_status import load_runtime_status
from weftmark.adapters.weft_plan import WeftPlanAdapter, WeftPlanError
from weftmark.application.change_binding import ChangeBindingError
from weftmark.application.bundle import (
    BundleError,
    BundleService,
    verification_to_payload,
    verify_bundle,
)
from weftmark.application.bundle_import import (
    BundleImportError,
    BundleImportService,
    import_result_to_payload,
    imported_bundle_to_payload,
)
from weftmark.application.claims import (
    ClaimConflict,
    ClaimService,
    ClaimServiceError,
    claim_to_payload,
)
from weftmark.application.ledger import LedgerService, LedgerServiceError
from weftmark.application.identifiers import new_id
from weftmark.application.frog_receipts import (
    FrogReceiptError,
    FrogReceiptService,
    receipt_result_to_payload,
    receipt_summary_to_payload,
    receipt_to_payload,
)
from weftmark.application.frog_promotions import (
    FrogPromotionError,
    FrogPromotionService,
    promotion_result_to_payload,
)
from weftmark.application.frog_task_import import (
    FrogTaskImportError,
    FrogTaskImportService,
    import_result_to_payload as frog_task_import_result_to_payload,
)
from weftmark.application.frog_planning import (
    FrogPlanningError,
    FrogPlanningService,
    selection_to_payload,
)
from weftmark.application.frog_parity import (
    FrogParityError,
    FrogParityService,
    frog_parity_to_payload,
)
from weftmark.application.frog_task_claims import (
    FrogTaskClaimError,
    FrogTaskClaimService,
    frog_task_claim_result_to_payload,
)
from weftmark.application.lifecycle import (
    LifecycleError,
    LifecyclePolicyError,
    LifecycleService,
)
from weftmark.application.evidence_runner import (
    CommandEvidenceRequest,
    EvidenceRunnerError,
)
from weftmark.application.local_workflow import (
    LocalWorkflowError,
    LocalWorkflowService,
    evidence_result_to_payload,
    review_summary_to_payload,
    scope_audit_to_payload,
)
from weftmark.application.plan_import import (
    PlanImportDriftError,
    PlanImportError,
    PlanImportService,
    plan_drift_to_payload,
    plan_import_result_to_payload,
    plan_inspection_to_payload,
)
from weftmark.application.ports.git import GitObjectId
from weftmark.application.status import StatusService, status_to_payload
from weftmark.application.runtime_registry import (
    RuntimeRegistryError,
    load_runtime_registry,
)
from weftmark.application.runtime_workers import (
    RuntimeWorkerError,
    RuntimeWorkerService,
    runtime_worker_record_to_payload,
)
from weftmark.application.task_planning import (
    TaskPlanningError,
    TaskPlanningService,
    task_selection_to_payload,
)
from weftmark.application.task_claims import (
    TaskClaimError,
    TaskClaimService,
    task_claim_result_to_payload,
)
from weftmark.application.task_completion import (
    TaskCompletionError,
    TaskCompletionService,
    task_completion_result_to_payload,
)
from weftmark.tui.settings import add_tui_arguments
from weftmark.application.task_reconciliation import (
    TaskReconciliationError,
    TaskReconciliationService,
    task_reconciliation_result_to_payload,
)
from weftmark.application.tasks import (
    TaskService,
    TaskServiceError,
    conflict_to_payload,
    dependency_to_payload,
    task_to_payload,
)
from weftmark.application.workspace import (
    WorkspaceError,
    WorkspaceService,
    binding_to_payload,
)
from weftmark.domain.changeset import ChangeSetError, ChangeSetState
from weftmark.domain.evidence import (
    EvidenceKind,
    EvidenceProducer,
    EvidenceState,
    ProducerKind,
)
from weftmark.domain.scope import Scope, ScopeError
from weftmark.domain.task import TaskError, TaskIntent, TaskPriority, TaskState


EXIT_INVALID = 2
EXIT_NOT_FOUND = 3
EXIT_LEDGER = 4
EXIT_POLICY = 5
EXIT_EVIDENCE_FAILED = 6
EXIT_EVIDENCE_UNAVAILABLE = 7
EXIT_CONFLICT = 8
EXIT_BUNDLE = 9


def _now() -> datetime:
    return datetime.now(timezone.utc)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="weftmark",
        description="Local coordination, Git lineage, evidence, and review.",
    )
    parser.add_argument("--repo", default=".", help="path inside the Git repository")
    parser.add_argument("--ledger", help="override the local JSONL ledger path")
    parser.add_argument("--json", action="store_true", help="emit structured JSON")
    parser.add_argument(
        "--no-pager", action="store_true", help="never page help or long output"
    )
    parser.add_argument(
        "--version", action="store_true", help="show version and installed capabilities"
    )
    # Attribution for evidence this invocation records. The id is an opaque
    # string kept verbatim in the ledger; an external worker names itself here
    # (e.g. a Sylvae run passes "sylvae:run/<id>", an OpenCode session
    # "opencode:session/<id>"). Defaults preserve the plain CLI producer.
    parser.add_argument(
        "--producer-id",
        default="weftmark-cli",
        help="attribute recorded evidence to this producer id (opaque)",
    )
    parser.add_argument(
        "--producer-kind",
        choices=tuple(kind.value for kind in ProducerKind),
        default=ProducerKind.WORKER.value,
        help="producer kind for recorded evidence (default: worker)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("status", help="summarize current local workspace records")
    tui = commands.add_parser("tui", help="open the interactive terminal reviewer")
    add_tui_arguments(tui)

    completion = commands.add_parser(
        "completion", help="print a shell completion script (bash or fish)"
    )
    completion.add_argument("shell", choices=("bash", "fish"))

    bundle = commands.add_parser("bundle", help="export and verify portable records")
    bundle_commands = bundle.add_subparsers(dest="bundle_command", required=True)
    bundle_export = bundle_commands.add_parser(
        "export", help="export one Change Set and related records"
    )
    bundle_export.add_argument("changeset_id")
    bundle_export.add_argument("--output")
    bundle_verify = bundle_commands.add_parser(
        "verify", help="verify an exported bundle offline"
    )
    bundle_verify.add_argument("path")
    bundle_import = bundle_commands.add_parser(
        "import", help="record a verified external bundle idempotently"
    )
    bundle_import.add_argument("path")
    bundle_commands.add_parser("list", help="list imported external bundles")
    bundle_show = bundle_commands.add_parser("show", help="show an imported bundle")
    bundle_show.add_argument("digest")

    ledger_commands = commands.add_parser("ledger", help="inspect durable ledger files")
    ledger_subcommands = ledger_commands.add_subparsers(
        dest="ledger_command", required=True
    )
    ledger_verify = ledger_subcommands.add_parser(
        "verify", help="verify the local ledger with Nostoi"
    )
    ledger_verify.add_argument("path", help="path to ledger.jsonl")
    ledger_attest = ledger_subcommands.add_parser("attest", help="Human-only Nostoi attestation of a ledger head")
    ledger_attest.add_argument("path")
    ledger_attest.add_argument("--principal", required=True)
    ledger_attest.add_argument("--key", default="~/.ssh/id_ed25519")
    ledger_check = ledger_subcommands.add_parser("verify-attestation", help="Verify a signature with a pinned key")
    ledger_check.add_argument("path")
    ledger_check.add_argument("--principal", required=True)
    ledger_check.add_argument("--allowed-signers", required=True)
    ledger_check.add_argument("--fingerprint", required=True)
    system = commands.add_parser("system", help="Optional runtime inventory, URLs and human workflows")
    system.add_argument("--snapshot", help="Minotaur runtime snapshot (or RAGBAZ_RUNTIME_STATUS)")

    task = commands.add_parser("task", help="manage native local task intent")
    task_commands = task.add_subparsers(dest="task_command", required=True)
    task_create = task_commands.add_parser("create", help="create native task intent")
    task_create.add_argument("id")
    task_create.add_argument("--title", required=True)
    task_create.add_argument("--why", help="why the task exists (or use --edit)")
    task_create.add_argument("--what", dest="what_text", help="deliverable (or use --edit)")
    task_create.add_argument("--roi-note")
    task_create.add_argument(
        "--edit", action="store_true",
        help="compose why/what/roi-note in $WEFTMARK_EDITOR (VISUAL, EDITOR, vi)",
    )
    task_create.add_argument(
        "--priority",
        choices=tuple(value.value for value in TaskPriority),
        default=TaskPriority.P2.value,
    )
    task_create.add_argument(
        "--state",
        choices=(TaskState.IDEA.value, TaskState.TODO.value),
        default=TaskState.TODO.value,
    )
    task_create.add_argument("--scope", action="append", default=[])
    task_show = task_commands.add_parser("show", help="show native task intent")
    task_show.add_argument("id")
    task_list = task_commands.add_parser("list", help="list native task intent")
    task_list.add_argument(
        "--state", choices=tuple(value.value for value in TaskState)
    )
    task_next = task_commands.add_parser(
        "next", help="rank dependency-eligible native task intent"
    )
    task_next.add_argument("--limit", type=int, default=1)
    task_claim = task_commands.add_parser(
        "claim", help="create or recover local work authority for native intent"
    )
    task_claim.add_argument("id", help="native task ID")
    task_claim.add_argument("--changeset-id")
    task_claim.add_argument("--claim-id")
    task_claim.add_argument("--base", default="HEAD")
    task_claim.add_argument("--agent", default="weftmark-cli")
    task_claim.add_argument("--session", default="local-session")
    task_claim.add_argument("--lease-seconds", type=int, default=1800)
    task_complete = task_commands.add_parser(
        "complete", help="complete reviewed merged native work and release its claim"
    )
    task_complete.add_argument("id", help="native task ID")
    task_complete.add_argument("--actor", default="weftmark-cli")
    task_complete.add_argument("--reason", required=True)
    task_reconcile = task_commands.add_parser(
        "reconcile",
        help="close an unclaimed task against merged, reviewed Change Set work",
    )
    task_reconcile.add_argument("id", help="native task ID")
    task_reconcile.add_argument(
        "--changeset-id", required=True, help="merged Change Set that did the work"
    )
    task_reconcile.add_argument(
        "--target-ref",
        default="HEAD",
        help="Git ref the Change Set head must be merged into (default: HEAD)",
    )
    task_reconcile.add_argument("--actor", default="weftmark-cli")
    task_reconcile.add_argument("--reason", required=True)
    task_plan = task_commands.add_parser(
        "plan", help="inspect or import reviewed source-plan intent"
    )
    task_plan_commands = task_plan.add_subparsers(
        dest="task_plan_command", required=True
    )
    for task_plan_command, help_text in (
        ("inspect", "compare source plans with the recorded import receipt"),
        ("import", "import source plans as non-authoritative native intent"),
    ):
        task_plan_parser = task_plan_commands.add_parser(
            task_plan_command, help=help_text
        )
        task_plan_parser.add_argument("--source-label", required=True)
        task_plan_parser.add_argument(
            "--plan-root",
            help="repository root containing tasks/*.weft.yml (defaults to --repo)",
        )
        task_plan_parser.add_argument(
            "--file",
            action="append",
            default=[],
            help="source-plan file relative to --plan-root; repeatable",
        )
    task_transition = task_commands.add_parser(
        "transition", help="record a non-terminal native task transition"
    )
    task_transition.add_argument("id")
    task_transition.add_argument(
        "state",
        choices=tuple(
            value.value for value in TaskState if value is not TaskState.DONE
        ),
    )
    task_transition.add_argument("--actor", default="weftmark-cli")
    task_transition.add_argument("--reason", required=True)
    task_dependency = task_commands.add_parser(
        "dependency", help="manage directed native task prerequisites"
    )
    task_dependency_commands = task_dependency.add_subparsers(
        dest="task_dependency_command", required=True
    )
    task_dependency_add = task_dependency_commands.add_parser(
        "add", help="declare TASK depends on DEPENDENCY"
    )
    task_dependency_add.add_argument("task_id")
    task_dependency_add.add_argument("depends_on_task_id")
    task_dependency_list = task_dependency_commands.add_parser(
        "list", help="list native task dependencies"
    )
    task_dependency_list.add_argument("--task")
    task_conflict = task_commands.add_parser(
        "conflict", help="manage symmetric native task conflicts"
    )
    task_conflict_commands = task_conflict.add_subparsers(
        dest="task_conflict_command", required=True
    )
    task_conflict_add = task_conflict_commands.add_parser(
        "add", help="declare a symmetric task scheduling conflict"
    )
    task_conflict_add.add_argument("left_task_id")
    task_conflict_add.add_argument("right_task_id")
    task_conflict_add.add_argument("--reason", required=True)
    task_conflict_list = task_conflict_commands.add_parser(
        "list", help="list native task conflicts"
    )
    task_conflict_list.add_argument("--task")

    runtime = commands.add_parser(
        "runtime", help="drive claim-gated disposable coding-agent workers"
    )
    runtime_commands = runtime.add_subparsers(dest="runtime_command", required=True)

    def add_runtime_provider_args(command: argparse.ArgumentParser) -> None:
        command.add_argument("--runtime-config")
        command.add_argument(
            "--runtime-provider",
            action="append",
            default=[],
            metavar="NAME=ARGV0:ARGV1[:cap=a,b]",
        )

    runtime_start = runtime_commands.add_parser("start", help="start a worker")
    runtime_start.add_argument("id", help="native task ID")
    runtime_start.add_argument("--provider", required=True)
    runtime_start.add_argument("--prompt", required=True)
    add_runtime_provider_args(runtime_start)
    runtime_status = runtime_commands.add_parser("status", help="observe a worker")
    runtime_status.add_argument("id", help="native task ID")
    add_runtime_provider_args(runtime_status)
    runtime_input = runtime_commands.add_parser("send-input", help="send one ACP prompt")
    runtime_input.add_argument("id", help="native task ID")
    runtime_input.add_argument("--data", required=True)
    add_runtime_provider_args(runtime_input)
    runtime_stop = runtime_commands.add_parser("stop", help="stop a worker")
    runtime_stop.add_argument("id", help="native task ID")
    add_runtime_provider_args(runtime_stop)

    frog = commands.add_parser("frog", help="import and inspect Frog plan snapshots")
    frog_commands = frog.add_subparsers(dest="frog_command", required=True)
    frog_snapshot = frog_commands.add_parser(
        "snapshot", help="manage read-only Frog snapshot receipts"
    )
    frog_snapshot_commands = frog_snapshot.add_subparsers(
        dest="frog_snapshot_command", required=True
    )
    frog_import = frog_snapshot_commands.add_parser(
        "import", help="capture and record one Frog database snapshot"
    )
    frog_import.add_argument("path")
    frog_import.add_argument("--source-label", required=True)
    frog_snapshot_commands.add_parser("list", help="list Frog snapshot receipts")
    frog_show = frog_snapshot_commands.add_parser(
        "show", help="show one Frog snapshot receipt"
    )
    frog_show.add_argument("digest")
    frog_parity = frog_commands.add_parser(
        "parity", help="compare one Frog snapshot with native WeftMark state"
    )
    frog_parity.add_argument("digest")
    frog_parity.add_argument("--repo-path")
    frog_parity.add_argument("--stale-after-seconds", type=int, default=3600)
    frog_task = frog_commands.add_parser("task", help="inspect imported Frog tasks")
    frog_task_commands = frog_task.add_subparsers(
        dest="frog_task_command", required=True
    )
    frog_task_list = frog_task_commands.add_parser(
        "list", help="list tasks from one Frog snapshot"
    )
    frog_task_list.add_argument("digest")
    frog_task_list.add_argument("--repo-path")
    frog_task_list.add_argument("--workflow-status")
    frog_task_next = frog_task_commands.add_parser(
        "next", help="rank advisory task intent eligible in one snapshot"
    )
    frog_task_next.add_argument("digest")
    frog_task_next.add_argument("--repo-path")
    frog_task_next.add_argument("--limit", type=int, default=1)
    frog_task_claim = frog_task_commands.add_parser(
        "claim", help="promote eligible imported intent and acquire local scopes"
    )
    frog_task_claim.add_argument("digest")
    frog_task_claim.add_argument("task_slug")
    frog_task_claim.add_argument("--id", help="local Change Set ID")
    frog_task_claim.add_argument("--claim-id")
    frog_task_claim.add_argument("--base", default="HEAD")
    frog_task_claim.add_argument("--agent", default="weftmark-cli")
    frog_task_claim.add_argument("--session", default="local-session")
    frog_task_claim.add_argument("--lease-seconds", type=int, default=1800)
    frog_task_claim.add_argument(
        "--scope",
        action="append",
        required=True,
        help="operator-approved local scope; imported Frog scopes are not authoritative",
    )
    frog_task_promote = frog_task_commands.add_parser(
        "promote", help="create local Change Set authority from imported intent"
    )
    frog_task_promote.add_argument("digest")
    frog_task_promote.add_argument("task_slug")
    frog_task_promote.add_argument("--id")
    frog_task_promote.add_argument("--base", default="HEAD")
    frog_task_promote.add_argument(
        "--scope",
        action="append",
        required=True,
        help="operator-approved local scope; imported Frog scopes are not authoritative",
    )
    frog_task_import = frog_task_commands.add_parser(
        "import",
        help="promote a selected Frog task/dependency/conflict graph into native intent",
    )
    frog_task_import.add_argument("digest")
    frog_task_import.add_argument(
        "--task",
        dest="task_slugs",
        action="append",
        required=True,
        help="Frog task slug to import into native intent (repeatable)",
    )
    frog_task_import.add_argument(
        "--scope",
        dest="scopes",
        action="append",
        required=True,
        metavar="TASK_SLUG=SCOPE",
        help=(
            "native scope for one imported task, e.g. core=file:src/core/** "
            "(repeatable; every selected task needs at least one)"
        ),
    )

    changeset = commands.add_parser("changeset", help="manage Change Sets")
    changeset_commands = changeset.add_subparsers(dest="changeset_command", required=True)

    create = changeset_commands.add_parser("create", help="create and activate a Change Set")
    create.add_argument("id", nargs="?")
    create.add_argument("--goal", required=True)
    create.add_argument("--base", default="HEAD", help="base Git revision")
    create.add_argument(
        "--scope",
        action="append",
        required=True,
        help="canonical scope such as file:src/** or contract:api-v1",
    )

    show = changeset_commands.add_parser("show", help="show the latest Change Set snapshot")
    show.add_argument("id")
    refresh = changeset_commands.add_parser(
        "refresh", help="record the latest Git head, diff, and dirty paths"
    )
    refresh.add_argument("id")
    refresh.add_argument("--base", help="replace the tracked base revision")
    changeset_commands.add_parser("list", help="list latest Change Set snapshots")
    transition = changeset_commands.add_parser(
        "transition", help="record a validated lifecycle transition"
    )
    transition.add_argument("id")
    transition.add_argument(
        "state",
        choices=tuple(
            state.value
            for state in ChangeSetState
            if state is not ChangeSetState.PLANNED
        ),
    )

    claim = commands.add_parser("claim", help="manage semantic Change Set leases")
    claim_commands = claim.add_subparsers(dest="claim_command", required=True)
    claim_acquire = claim_commands.add_parser(
        "acquire", help="atomically acquire every declared Change Set scope"
    )
    claim_acquire.add_argument("changeset_id")
    claim_acquire.add_argument("--id")
    claim_acquire.add_argument("--agent", default="weftmark-cli")
    claim_acquire.add_argument("--session", default="local-session")
    claim_acquire.add_argument("--lease-seconds", type=int, default=1800)
    claim_show = claim_commands.add_parser("show", help="show a stored claim")
    claim_show.add_argument("id")
    claim_list = claim_commands.add_parser("list", help="list latest claims")
    claim_list.add_argument("--changeset")
    claim_renew = claim_commands.add_parser("renew", help="extend an active claim")
    claim_renew.add_argument("id")
    claim_renew.add_argument("--agent", default="weftmark-cli")
    claim_renew.add_argument("--session", default="local-session")
    claim_renew.add_argument("--extend-seconds", type=int, default=1800)
    claim_release = claim_commands.add_parser("release", help="release an active claim")
    claim_release.add_argument("id")
    claim_release.add_argument("--agent", default="weftmark-cli")
    claim_release.add_argument("--session", default="local-session")
    claim_release.add_argument("--reason", required=True)

    scope = commands.add_parser("scope", help="audit declared file and semantic scope")
    scope_commands = scope.add_subparsers(dest="scope_command", required=True)
    scope_audit = scope_commands.add_parser("audit", help="refresh and audit a Change Set")
    scope_audit.add_argument("changeset_id")
    scope_audit.add_argument(
        "--semantic-change",
        action="append",
        default=[],
        help="observed non-file scope such as contract:api-v1",
    )
    scope_amend = scope_commands.add_parser(
        "amend",
        help=(
            "explicitly widen a Change Set's declared scope under the owning "
            "claim; never narrows it and never bypasses claim ownership"
        ),
    )
    scope_amend.add_argument("claim_id", help="the active claim that owns this Change Set")
    scope_amend.add_argument(
        "--scope",
        dest="added_scopes",
        action="append",
        required=True,
        help="scope to add, e.g. file:docs/dogfood-log.md (repeatable)",
    )
    scope_amend.add_argument(
        "--reason",
        required=True,
        help="why this scope needed to widen after the Change Set was already claimed",
    )
    scope_amend.add_argument("--agent", default="weftmark-cli")
    scope_amend.add_argument("--session", default="local-session")

    evidence = commands.add_parser("evidence", help="capture and inspect proof")
    evidence_commands = evidence.add_subparsers(dest="evidence_command", required=True)
    evidence_run = evidence_commands.add_parser("run", help="run commit-bound local evidence")
    evidence_run.add_argument("changeset_id")
    evidence_run.add_argument("--id")
    evidence_run.add_argument(
        "--kind",
        choices=tuple(kind.value for kind in EvidenceKind),
        default=EvidenceKind.TEST.value,
    )
    evidence_run.add_argument("--cwd", help="command directory inside the worktree")
    evidence_run.add_argument("--timeout", type=float, default=300.0)
    evidence_run.add_argument("--redact-index", type=int, action="append", default=[])
    evidence_run.add_argument(
        "--command",
        dest="argv",
        nargs=argparse.REMAINDER,
        required=True,
        help="command and arguments; must be the final CLI option",
    )
    evidence_show = evidence_commands.add_parser("show", help="show stored evidence")
    evidence_show.add_argument("id")
    evidence_list = evidence_commands.add_parser("list", help="list stored evidence")
    evidence_list.add_argument("--changeset")

    review = commands.add_parser("review", help="produce and inspect readiness decisions")
    review_commands = review.add_subparsers(dest="review_command", required=True)
    review_create = review_commands.add_parser("create", help="evaluate current readiness")
    review_create.add_argument("changeset_id")
    review_create.add_argument("--id")
    review_create.add_argument("--author", default="weftmark-cli")
    review_create.add_argument(
        "--require",
        action="append",
        default=[],
        choices=tuple(kind.value for kind in EvidenceKind),
    )
    review_create.add_argument(
        "--optional",
        action="append",
        default=[],
        choices=tuple(kind.value for kind in EvidenceKind),
    )
    review_create.add_argument("--semantic-change", action="append", default=[])
    review_show = review_commands.add_parser("show", help="show a stored review")
    review_show.add_argument("id")
    review_list = review_commands.add_parser("list", help="list stored reviews")
    review_list.add_argument("--changeset")

    handoff = commands.add_parser("handoff", help="create and inspect continuation records")
    handoff_commands = handoff.add_subparsers(dest="handoff_command", required=True)
    handoff_create = handoff_commands.add_parser("create", help="create a clean-head handoff")
    handoff_create.add_argument("changeset_id")
    handoff_create.add_argument("--id")
    handoff_create.add_argument("--task", required=True)
    handoff_create.add_argument("--next", required=True, dest="next_action")
    handoff_create.add_argument("--created-by", default="weftmark-cli")
    handoff_create.add_argument("--receiver")
    handoff_create.add_argument("--known-failure", action="append", default=[])
    handoff_create.add_argument("--supersedes")
    handoff_show = handoff_commands.add_parser("show", help="show a stored handoff")
    handoff_show.add_argument("id")
    handoff_list = handoff_commands.add_parser("list", help="list stored handoffs")
    handoff_list.add_argument("--changeset")
    return parser


def _help_target(
    parser: argparse.ArgumentParser, argv: Sequence[str]
) -> argparse.ArgumentParser:
    """Find the parser whose help was requested, without running the command."""
    current = parser
    consumes_value = {"--repo", "--ledger", "--producer-id", "--producer-kind"}
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in ("-h", "--help"):
            return current
        if token in consumes_value:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        subparsers = next(
            (action for action in current._actions if isinstance(action, argparse._SubParsersAction)),
            None,
        )
        if subparsers and token in subparsers.choices:
            current = subparsers.choices[token]
            index += 1
            continue
        break
    return current


_TASK_EDIT_TEMPLATE = """\
# WeftMark task intent for {task_id}
# Replace the placeholders, then save and exit. Lines starting with # are ignored.
why:
    WHY THIS TASK EXISTS
what:
    WHAT WILL BE DELIVERED
roi_note:
"""


def _parse_task_draft(text: str) -> dict[str, str]:
    """Read ``key:`` sections from a short editor draft."""
    result: dict[str, list[str]] = {}
    current: str | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith(":") and line[:-1] in {"why", "what", "roi_note"}:
            current = line[:-1]
            result.setdefault(current, [])
            continue
        if current is not None:
            result[current].append(line)
    return {key: " ".join(parts).strip() for key, parts in result.items()}


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    # These surfaces must work outside a Git repository and touch no ledger.
    if "--version" in argv and "--help" not in argv and "-h" not in argv:
        payload = version_payload()
        if "--json" in argv:
            json_line(payload)
        else:
            print(version_text(payload))
        return 0
    if "-h" in argv or "--help" in argv:
        target = _help_target(parser, argv)
        help_text = target.format_help()
        if target is parser:
            help_text = help_banner() + "\n" + help_text
        if "--no-pager" in argv:
            print(help_text, end="")
        else:
            page_text(help_text)
        return 0
    args = parser.parse_args(argv)
    # Handled before any repo/ledger setup: completion needs no workspace.
    if args.command == "completion":
        print(completion_script(args.shell, parser), end="")
        return 0
    try:
        if args.command == "system":
            payload = load_runtime_status(args.snapshot)
            source = args.snapshot or os.environ.get("RAGBAZ_RUNTIME_STATUS")
            unavailable = payload["status"] == "unavailable"
            if args.json:
                payload["ok"] = not unavailable
                if unavailable:
                    payload.update(_failure_fields(
                        f"Runtime snapshot {source} is unreadable or invalid.",
                        "RUNTIME_SNAPSHOT_UNAVAILABLE",
                        "Fix RAGBAZ_RUNTIME_STATUS or --snapshot with a valid "
                        "ragbaz.runtime-status.v1 file; native workflows remain available.",
                        {"source": source},
                    ))
                print(json.dumps(payload, sort_keys=True))
            else:
                print("\n".join(payload["summary"]))
                if unavailable:
                    _emit_error(
                        f"Runtime snapshot {source} is unreadable or invalid.",
                        json_output=False,
                        code="RUNTIME_SNAPSHOT_UNAVAILABLE",
                        remediation="Fix RAGBAZ_RUNTIME_STATUS or --snapshot; native workflows remain available.",
                    )
            return EXIT_INVALID if unavailable else 0
        if args.command == "ledger" and args.ledger_command in ("attest", "verify-attestation"):
            return attestation_command(
                args.path, principal=args.principal, key=getattr(args, "key", None),
                allowed_signers=getattr(args, "allowed_signers", None),
                fingerprint=getattr(args, "fingerprint", None), json_output=args.json,
            )
        if args.command == "bundle" and args.bundle_command == "verify":
            verification = verification_to_payload(verify_bundle(read_bundle(args.path)))
            _emit_bundle_verification(verification, json_output=args.json)
            return 0
        if args.command == "ledger" and args.ledger_command == "verify":
            report = verify_with_nostoi(args.path)
            failure = _failure_fields(
                f"Ledger {report.get('path', args.path)} failed verification: "
                f"{report.get('problem') or 'unknown problem'}",
                None if report["ok"] else "LEDGER_INVALID",
                None if report["ok"] else (
                    "Inspect the first reported problem or restore the ledger "
                    "from a verified backup; see docs/SQLITE-LEDGER.md."
                ),
                {"path": report.get("path", args.path), "problem": report.get("problem")},
            )
            payload = {"ok": report["ok"], "nostoi": report, **failure}
            if args.json:
                print(json.dumps(payload, sort_keys=True))
            else:
                status = "verified" if report["ok"] else "INVALID"
                print(
                    f"{status}: {report.get('format', 'unknown format')} "
                    f"{report.get('verified', 0)} record(s) in {report.get('path', args.path)}"
                )
                if report.get("problem"):
                    print(f"  first problem: {report['problem']}")
                attestation = report.get("attestation")
                if isinstance(attestation, dict):
                    if attestation.get("present"):
                        print(f"  attestation: {attestation.get('principal', 'unknown')} "
                              f"with key {attestation.get('fingerprint', 'unknown')} "
                              f"at seq {attestation.get('seq', '?')}; signature unchecked")
                        print("  names the reported head" if attestation.get("covers_head") else
                              "  names a different position; verify-attestation checks prefix coverage")
                    else:
                        print("  no attestation; sign deliberately with weftmark ledger attest PATH --principal YOU")
            if not report["ok"]:
                _emit_error(
                    f"Ledger {report.get('path', args.path)} failed verification: "
                    f"{report.get('problem') or 'unknown problem'}",
                    json_output=False,
                    code="LEDGER_INVALID",
                    remediation=failure["remediation"],
                )
            return 0 if report["ok"] else EXIT_LEDGER
        if args.command == "tui":
            try:
                from weftmark.tui.app import run_tui
            except ImportError:
                print(
                    "weftmark tui: the terminal reviewer needs the 'tui' extra: "
                    "pip install '.[tui]' (from a clone; see docs/INSTALL.md)",
                    file=sys.stderr,
                )
                return 1
            return run_tui(
                args.repo,
                args.ledger,
                json_output=args.json,
                theme=args.theme,
                nerd_font=args.nerd_font,
            )
        git = LocalGit(args.repo)
        repository = git.repository()
        ledger_path = _ledger_path(args.ledger, repository.id)
        ledger = LedgerService(JsonlLedger(ledger_path))
        workspace = WorkspaceService(git, ledger)
        claims = ClaimService(workspace, ledger)
        workflow = LocalWorkflowService(
            workspace,
            ledger,
            EvidenceProducer(ProducerKind(args.producer_kind), args.producer_id),
        )
        lifecycle = LifecycleService(workspace, workflow)
        bundles = BundleService(workspace, claims, workflow)
        bundle_imports = BundleImportService(ledger)
        frog_receipts = FrogReceiptService(ledger)
        frog_promotions = FrogPromotionService(frog_receipts, workspace, ledger)
        frog_planning = FrogPlanningService(frog_receipts)
        frog_task_claims = FrogTaskClaimService(
            frog_planning, frog_promotions, claims
        )
        tasks = TaskService(ledger)
        frog_task_import = FrogTaskImportService(frog_receipts, tasks, ledger)
        frog_parity = FrogParityService(
            frog_receipts, tasks, workspace, claims, ledger
        )
        task_planning = TaskPlanningService(tasks)
        task_claims = TaskClaimService(
            task_planning, tasks, workspace, claims, ledger
        )
        task_completions = TaskCompletionService(task_claims, claims, ledger)
        task_reconciliations = TaskReconciliationService(ledger, git)
        plan_imports = PlanImportService(tasks, ledger)

        def runtime_workers() -> RuntimeWorkerService:
            registry = load_runtime_registry(
                config_path=args.runtime_config,
                cli_flags=args.runtime_provider,
            )

            def adapter_factory(provider_name: str) -> AcpRuntimeProxy:
                provider = registry.get(provider_name)
                return AcpRuntimeProxy(AcpProviderSpec(provider.name, provider.argv))

            repo_path = repository.worktree or str(Path(args.repo).resolve())
            return RuntimeWorkerService(
                task_claims,
                claims,
                registry,
                adapter_factory,
                repo_path,
                ledger,
                lambda change_set_id: GitObjectId(
                    workspace.require_change_set(change_set_id).change_set.base_sha
                ),
            )

        if args.command == "status":
            payload = status_to_payload(
                StatusService(workspace, claims, workflow).summarize(
                    observed_at=_now()
                )
            )
            _emit_status(payload, json_output=args.json)
            return 0
        if args.command == "task" and args.task_command == "create":
            why, what, roi_note = args.why, args.what_text, args.roi_note
            if args.edit:
                draft = edit_text(_TASK_EDIT_TEMPLATE.format(task_id=args.id))
                if draft is None:
                    _emit_error(
                        f"Editor failed or was cancelled; nothing was created. "
                        f"Set WEFTMARK_EDITOR, VISUAL or EDITOR to a working editor.",
                        json_output=args.json,
                    )
                    return EXIT_INVALID
                fields = _parse_task_draft(draft)
                why = fields.get("why") or why
                what = fields.get("what") or what
                roi_note = fields.get("roi_note") or roi_note
            missing = [
                name for name, value in (("--why", why), ("--what", what)) if not value
            ]
            if missing:
                _emit_error(
                    f"Task {args.id} needs {' and '.join(missing)}. "
                    "Use --why and --what, or --edit.",
                    json_output=args.json,
                )
                return EXIT_INVALID
            created_at = _now()
            value = tasks.create(
                TaskIntent.create(
                    id=args.id,
                    title=args.title,
                    why=why,
                    what=what,
                    roi_note=roi_note,
                    priority=TaskPriority(args.priority),
                    state=TaskState(args.state),
                    scopes=tuple(Scope.parse(value) for value in args.scope),
                    created_at=created_at,
                )
            )
            _emit_task(task_to_payload(value), json_output=args.json, action="created")
            return 0
        if args.command == "task" and args.task_command == "show":
            value = tasks.get(args.id)
            if value is None:
                _emit_error(f"Task not found: {args.id}", json_output=args.json)
                return EXIT_NOT_FOUND
            _emit_task(task_to_payload(value), json_output=args.json)
            return 0
        if args.command == "task" and args.task_command == "complete":
            result = task_completions.complete(
                args.id,
                actor_id=args.actor,
                reason=args.reason,
                completed_at=_now(),
            )
            _emit_native_task_completion(
                task_completion_result_to_payload(result), json_output=args.json
            )
            return 0
        if args.command == "task" and args.task_command == "reconcile":
            result = task_reconciliations.reconcile(
                args.id,
                change_set_id=args.changeset_id,
                target_ref=args.target_ref,
                actor_id=args.actor,
                reason=args.reason,
                reconciled_at=_now(),
            )
            _emit_native_task_reconciliation(
                task_reconciliation_result_to_payload(result), json_output=args.json
            )
            return 0
        if args.command == "task" and args.task_command == "list":
            state = None if args.state is None else TaskState(args.state)
            payloads = [
                task_to_payload(value)
                for value in tasks.list()
                if state is None or value.state is state
            ]
            _emit_task_list(payloads, json_output=args.json)
            return 0
        if args.command == "task" and args.task_command == "next":
            _emit_native_task_selection(
                task_selection_to_payload(task_planning.next(limit=args.limit)),
                json_output=args.json,
            )
            return 0
        if args.command == "task" and args.task_command == "claim":
            claimed_at = _now()
            result = task_claims.claim(
                args.id,
                change_set_id=args.changeset_id,
                claim_id=args.claim_id,
                base_revision=args.base,
                agent_id=args.agent,
                session_id=args.session,
                claimed_at=claimed_at,
                lease_seconds=args.lease_seconds,
            )
            _emit_native_task_claim(
                task_claim_result_to_payload(result, observed_at=claimed_at),
                json_output=args.json,
            )
            return 0
        if args.command == "task" and args.task_command == "plan":
            plan_root = args.plan_root or repository.worktree or args.repo
            snapshot = WeftPlanAdapter(plan_root).load(args.file or None)
            if args.task_plan_command == "inspect":
                _emit_source_plan_inspection(
                    plan_inspection_to_payload(
                        plan_imports.inspect_snapshot(
                            snapshot, source_label=args.source_label
                        )
                    ),
                    json_output=args.json,
                )
                return 0
            result = plan_imports.import_snapshot(
                snapshot,
                source_label=args.source_label,
                imported_at=_now(),
            )
            _emit_source_plan_import(
                plan_import_result_to_payload(result), json_output=args.json
            )
            return 0
        if args.command == "runtime" and args.runtime_command == "start":
            record = runtime_workers().start(
                args.id, provider=args.provider, prompt=args.prompt, started_at=_now()
            )
            _emit_runtime_worker(runtime_worker_record_to_payload(record), json_output=args.json)
            return 0
        if args.command == "runtime" and args.runtime_command == "status":
            record = runtime_workers().status(args.id, observed_at=_now())
            _emit_runtime_worker(runtime_worker_record_to_payload(record), json_output=args.json)
            return 0
        if args.command == "runtime" and args.runtime_command == "send-input":
            record = runtime_workers().send_input(args.id, args.data, observed_at=_now())
            _emit_runtime_worker(runtime_worker_record_to_payload(record), json_output=args.json)
            return 0
        if args.command == "runtime" and args.runtime_command == "stop":
            record = runtime_workers().stop(args.id, observed_at=_now())
            _emit_runtime_worker(runtime_worker_record_to_payload(record), json_output=args.json)
            return 0
        if args.command == "task" and args.task_command == "transition":
            value = tasks.transition(
                args.id,
                state=TaskState(args.state),
                actor_id=args.actor,
                rationale=args.reason,
                occurred_at=_now(),
            )
            _emit_task(
                task_to_payload(value), json_output=args.json, action="transitioned"
            )
            return 0
        if (
            args.command == "task"
            and args.task_command == "dependency"
            and args.task_dependency_command == "add"
        ):
            result = tasks.add_dependency(
                args.task_id, args.depends_on_task_id, created_at=_now()
            )
            _emit_task_relation(
                dependency_to_payload(result.relation),
                relation="dependency",
                created=result.created,
                json_output=args.json,
            )
            return 0
        if (
            args.command == "task"
            and args.task_command == "dependency"
            and args.task_dependency_command == "list"
        ):
            payloads = [
                dependency_to_payload(value)
                for value in tasks.dependencies()
                if args.task is None or value.task_id == args.task
            ]
            _emit_task_relation_list(
                payloads, relation="dependencies", json_output=args.json
            )
            return 0
        if (
            args.command == "task"
            and args.task_command == "conflict"
            and args.task_conflict_command == "add"
        ):
            result = tasks.add_conflict(
                args.left_task_id,
                args.right_task_id,
                reason=args.reason,
                created_at=_now(),
            )
            _emit_task_relation(
                conflict_to_payload(result.relation),
                relation="conflict",
                created=result.created,
                json_output=args.json,
            )
            return 0
        if (
            args.command == "task"
            and args.task_command == "conflict"
            and args.task_conflict_command == "list"
        ):
            payloads = [
                conflict_to_payload(value)
                for value in tasks.conflicts()
                if args.task is None or value.includes(args.task)
            ]
            _emit_task_relation_list(
                payloads, relation="conflicts", json_output=args.json
            )
            return 0
        if args.command == "bundle" and args.bundle_command == "export":
            payload = bundles.export(args.changeset_id, exported_at=_now())
            if args.output:
                output = write_bundle(args.output, payload)
                _emit_bundle_file(
                    output,
                    digest=payload["digest"],
                    change_set_id=args.changeset_id,
                    json_output=args.json,
                )
            else:
                print(json.dumps(payload, sort_keys=True, indent=None if args.json else 2))
            return 0
        if args.command == "bundle" and args.bundle_command == "import":
            result = bundle_imports.import_bundle(
                read_bundle(args.path), imported_at=_now()
            )
            _emit_bundle_import(
                import_result_to_payload(result), json_output=args.json
            )
            return 0
        if args.command == "bundle" and args.bundle_command == "list":
            payloads = [
                {
                    "digest": value.digest,
                    "change_set_id": value.change_set_id,
                    "imported_at": value.imported_at.isoformat(),
                }
                for value in bundle_imports.list()
            ]
            _emit_bundle_import_list(payloads, json_output=args.json)
            return 0
        if args.command == "bundle" and args.bundle_command == "show":
            value = bundle_imports.get(args.digest)
            if value is None:
                _emit_error(
                    f"Imported bundle not found: {args.digest}",
                    json_output=args.json,
                )
                return EXIT_NOT_FOUND
            payload = imported_bundle_to_payload(value)
            if args.json:
                print(json.dumps({"ok": True, "imported_bundle": payload}, sort_keys=True))
            else:
                print(json.dumps(payload, sort_keys=True, indent=2))
            return 0
        if (
            args.command == "frog"
            and args.frog_command == "snapshot"
            and args.frog_snapshot_command == "import"
        ):
            captured_at = _now()
            snapshot = read_frog_snapshot(
                args.path,
                source_label=args.source_label,
                captured_at=captured_at,
            )
            result = frog_receipts.record(
                snapshot.to_payload(), imported_at=_now()
            )
            _emit_frog_receipt_result(
                receipt_result_to_payload(result), json_output=args.json
            )
            return 0
        if (
            args.command == "frog"
            and args.frog_command == "snapshot"
            and args.frog_snapshot_command == "list"
        ):
            payloads = [
                receipt_summary_to_payload(receipt)
                for receipt in frog_receipts.list()
            ]
            _emit_frog_receipt_list(payloads, json_output=args.json)
            return 0
        if (
            args.command == "frog"
            and args.frog_command == "snapshot"
            and args.frog_snapshot_command == "show"
        ):
            receipt = frog_receipts.get(args.digest)
            if receipt is None:
                _emit_error(
                    f"Frog snapshot not found: {args.digest}",
                    json_output=args.json,
                )
                return EXIT_NOT_FOUND
            payload = receipt_to_payload(receipt)
            if args.json:
                print(json.dumps({"ok": True, "frog_snapshot": payload}, sort_keys=True))
            else:
                _emit_frog_receipt_summary(payload)
            return 0
        if (
            args.command == "frog"
            and args.frog_command == "parity"
        ):
            report = frog_parity.compare(
                args.digest,
                observed_at=_now(),
                repo_path=args.repo_path,
                stale_after_seconds=args.stale_after_seconds,
            )
            payload = frog_parity_to_payload(report)
            _emit_frog_parity(payload, json_output=args.json)
            return 0 if report.cutover_ready else EXIT_POLICY
        if (
            args.command == "frog"
            and args.frog_command == "task"
            and args.frog_task_command == "list"
        ):
            tasks = frog_receipts.tasks(
                args.digest,
                repo_path=args.repo_path,
                workflow_status=args.workflow_status,
            )
            if tasks is None:
                _emit_error(
                    f"Frog snapshot not found: {args.digest}",
                    json_output=args.json,
                )
                return EXIT_NOT_FOUND
            _emit_frog_task_list(list(tasks), json_output=args.json)
            return 0
        if (
            args.command == "frog"
            and args.frog_command == "task"
            and args.frog_task_command == "promote"
        ):
            result = frog_promotions.promote(
                args.digest,
                args.task_slug,
                change_set_id=args.id,
                base_revision=args.base,
                scopes=tuple(Scope.parse(value) for value in args.scope),
                promoted_at=_now(),
            )
            _emit_frog_promotion(
                promotion_result_to_payload(result), json_output=args.json
            )
            return 0
        if (
            args.command == "frog"
            and args.frog_command == "task"
            and args.frog_task_command == "import"
        ):
            scopes_by_task = _parse_frog_import_scopes(args.scopes, args.task_slugs)
            result = frog_task_import.import_tasks(
                args.digest,
                args.task_slugs,
                scopes_by_task=scopes_by_task,
                imported_at=_now(),
            )
            _emit_frog_task_import(
                frog_task_import_result_to_payload(result), json_output=args.json
            )
            return 0
        if (
            args.command == "frog"
            and args.frog_command == "task"
            and args.frog_task_command == "next"
        ):
            selection = frog_planning.next(
                args.digest,
                repo_path=args.repo_path,
                limit=args.limit,
            )
            _emit_frog_task_selection(
                selection_to_payload(selection), json_output=args.json
            )
            return 0
        if (
            args.command == "frog"
            and args.frog_command == "task"
            and args.frog_task_command == "claim"
        ):
            claimed_at = _now()
            result = frog_task_claims.claim(
                args.digest,
                args.task_slug,
                change_set_id=args.id,
                claim_id=args.claim_id,
                base_revision=args.base,
                scopes=tuple(Scope.parse(value) for value in args.scope),
                agent_id=args.agent,
                session_id=args.session,
                claimed_at=claimed_at,
                lease_seconds=args.lease_seconds,
            )
            _emit_frog_task_claim(
                frog_task_claim_result_to_payload(result, observed_at=claimed_at),
                json_output=args.json,
            )
            return 0

        if args.command == "changeset" and args.changeset_command == "create":
            result = _create_changeset(args, workspace)
            _emit(result, json_output=args.json, action="created")
            return 0
        if args.command == "changeset" and args.changeset_command == "show":
            binding = workspace.get_change_set(args.id)
            if binding is None:
                _emit_error(f"Change Set not found: {args.id}", json_output=args.json)
                return EXIT_NOT_FOUND
            _emit(binding_to_payload(binding), json_output=args.json)
            return 0
        if args.command == "changeset" and args.changeset_command == "refresh":
            binding = workspace.refresh_change_set(
                args.id,
                observed_at=_now(),
                base_revision=args.base,
            )
            _emit(
                binding_to_payload(binding),
                json_output=args.json,
                action="refreshed",
            )
            return 0
        if args.command == "changeset" and args.changeset_command == "list":
            result = [
                binding_to_payload(binding)
                for binding in workspace.list_change_sets()
            ]
            _emit_list(result, json_output=args.json)
            return 0
        if args.command == "changeset" and args.changeset_command == "transition":
            binding = lifecycle.transition(
                args.id,
                state=ChangeSetState(args.state),
                transitioned_at=_now(),
            )
            _emit(
                binding_to_payload(binding),
                json_output=args.json,
                action="transitioned",
            )
            return 0
        if args.command == "claim" and args.claim_command == "acquire":
            observed_at = _now()
            value = claims.acquire(
                args.changeset_id,
                id=args.id or new_id("claim", at=observed_at),
                agent_id=args.agent,
                session_id=args.session,
                acquired_at=observed_at,
                lease_seconds=args.lease_seconds,
            )
            _emit_claim(
                claim_to_payload(value, observed_at=observed_at),
                json_output=args.json,
            )
            return 0
        if args.command == "claim" and args.claim_command == "show":
            value = claims.get(args.id)
            if value is None:
                _emit_error(f"Claim not found: {args.id}", json_output=args.json)
                return EXIT_NOT_FOUND
            _emit_claim(
                claim_to_payload(value, observed_at=_now()),
                json_output=args.json,
            )
            return 0
        if args.command == "claim" and args.claim_command == "list":
            observed_at = _now()
            payloads = [
                claim_to_payload(value, observed_at=observed_at)
                for value in claims.list(change_set_id=args.changeset)
            ]
            _emit_claim_list(payloads, json_output=args.json)
            return 0
        if args.command == "claim" and args.claim_command == "renew":
            observed_at = _now()
            value = claims.renew(
                args.id,
                agent_id=args.agent,
                session_id=args.session,
                renewed_at=observed_at,
                extend_seconds=args.extend_seconds,
            )
            _emit_claim(
                claim_to_payload(value, observed_at=observed_at),
                json_output=args.json,
            )
            return 0
        if args.command == "claim" and args.claim_command == "release":
            observed_at = _now()
            value = claims.release(
                args.id,
                agent_id=args.agent,
                session_id=args.session,
                released_at=observed_at,
                reason=args.reason,
            )
            _emit_claim(
                claim_to_payload(value, observed_at=observed_at),
                json_output=args.json,
            )
            return 0
        if args.command == "scope" and args.scope_command == "audit":
            result = workflow.audit_scope(
                args.changeset_id,
                semantic_changes=tuple(
                    Scope.parse(value) for value in args.semantic_change
                ),
                audited_at=_now(),
            )
            payload = scope_audit_to_payload(
                result, change_set_id=args.changeset_id
            )
            _emit_scope(payload, json_output=args.json)
            return 0 if result.is_within_scope else EXIT_POLICY
        if args.command == "scope" and args.scope_command == "amend":
            _claim, amended = claims.extend_scope(
                args.claim_id,
                added_scopes=tuple(Scope.parse(value) for value in args.added_scopes),
                reason=args.reason,
                agent_id=args.agent,
                session_id=args.session,
                extended_at=_now(),
            )
            _emit(
                binding_to_payload(amended),
                json_output=args.json,
                action="scope amended",
            )
            return 0
        if args.command == "evidence" and args.evidence_command == "run":
            argv = tuple(args.argv)
            binding = workspace.require_change_set(args.changeset_id)
            observed_at = _now()
            result = workflow.run_evidence(
                args.changeset_id,
                CommandEvidenceRequest(
                    id=args.id or new_id("evidence", at=observed_at),
                    kind=EvidenceKind(args.kind),
                    argv=argv,
                    cwd=args.cwd or binding.latest.worktree,
                    redact_argv_indexes=frozenset(args.redact_index),
                    timeout_seconds=args.timeout,
                ),
                observed_at=observed_at,
            )
            evidence_payload = evidence_result_to_payload(result)
            failure: dict[str, Any] | None = None
            if result.evidence.state in (EvidenceState.FAILED, EvidenceState.UNAVAILABLE):
                command = evidence_payload.get("command") or {}
                argv = " ".join(command.get("argv") or []) or "(no command)"
                cwd = command.get("cwd", "unknown cwd")
                state = result.evidence.state
                failure = {
                    "code": "EVIDENCE_FAILED" if state is EvidenceState.FAILED else "EVIDENCE_UNAVAILABLE",
                    "message": (
                        f"Evidence {evidence_payload['id']} for Change Set "
                        f"{evidence_payload['subject']['id']} at "
                        f"{evidence_payload['bound_commit_sha']} did not pass: "
                        f"{evidence_payload['detail'] or state.value} ({argv})"
                    ),
                    "remediation": (
                        f"Rerun '{argv}' in {cwd} to see its output, then record "
                        "a new evidence id with weftmark evidence run --id <new-id>."
                    ),
                    "record": {
                        "id": evidence_payload["id"],
                        "exit_code": evidence_payload.get("exit_code"),
                        "stdout_digest": evidence_payload.get("stdout_digest"),
                        "stderr_digest": evidence_payload.get("stderr_digest"),
                    },
                }
            _emit_evidence(evidence_payload, json_output=args.json, failure=failure)
            if result.evidence.state is EvidenceState.PASSED:
                return 0
            if result.evidence.state is EvidenceState.FAILED:
                return EXIT_EVIDENCE_FAILED
            return EXIT_EVIDENCE_UNAVAILABLE
        if args.command == "evidence" and args.evidence_command == "show":
            result = workflow.get_evidence(args.id)
            if result is None:
                _emit_error(f"Evidence not found: {args.id}", json_output=args.json)
                return EXIT_NOT_FOUND
            _emit_evidence(
                evidence_result_to_payload(result), json_output=args.json
            )
            return 0
        if args.command == "evidence" and args.evidence_command == "list":
            results = workflow.list_evidence(change_set_id=args.changeset)
            payloads = [evidence_result_to_payload(result) for result in results]
            _emit_evidence_list(payloads, json_output=args.json)
            return 0
        if args.command == "review" and args.review_command == "create":
            required = args.require or [EvidenceKind.TEST.value]
            decided_at = _now()
            summary = workflow.review(
                args.changeset_id,
                decision_id=args.id or new_id("review", at=decided_at),
                author_id=args.author,
                required_kinds=tuple(EvidenceKind(value) for value in required),
                optional_kinds=tuple(EvidenceKind(value) for value in args.optional),
                semantic_changes=tuple(
                    Scope.parse(value) for value in args.semantic_change
                ),
                decided_at=decided_at,
            )
            payload = review_summary_to_payload(summary)
            _emit_review(payload, json_output=args.json)
            return 0 if summary.is_releasable else EXIT_POLICY
        if args.command == "review" and args.review_command == "show":
            payload = workflow.get_review(args.id)
            if payload is None:
                _emit_error(f"Review not found: {args.id}", json_output=args.json)
                return EXIT_NOT_FOUND
            _emit_review(payload, json_output=args.json)
            return 0
        if args.command == "review" and args.review_command == "list":
            payloads = list(workflow.list_reviews(change_set_id=args.changeset))
            _emit_review_list(payloads, json_output=args.json)
            return 0
        if args.command == "handoff" and args.handoff_command == "create":
            created_at = _now()
            handoff = workflow.create_handoff(
                args.changeset_id,
                id=args.id or new_id("handoff", at=created_at),
                task_id=args.task,
                next_action=args.next_action,
                created_by=args.created_by,
                created_at=created_at,
                intended_receiver_id=args.receiver,
                known_failures=tuple(args.known_failure),
                supersedes_id=args.supersedes,
            )
            _emit_handoff(handoff.to_dict(), json_output=args.json)
            return 0
        if args.command == "handoff" and args.handoff_command == "show":
            handoff = workflow.get_handoff(args.id)
            if handoff is None:
                _emit_error(f"Handoff not found: {args.id}", json_output=args.json)
                return EXIT_NOT_FOUND
            _emit_handoff(handoff.to_dict(), json_output=args.json)
            return 0
        if args.command == "handoff" and args.handoff_command == "list":
            payloads = [
                handoff.to_dict()
                for handoff in workflow.list_handoffs(
                    change_set_id=args.changeset
                )
            ]
            _emit_handoff_list(payloads, json_output=args.json)
            return 0
    except LifecyclePolicyError as error:
        _emit_error(str(error), json_output=args.json)
        return EXIT_POLICY
    except ClaimConflict as error:
        _emit_error(str(error), json_output=args.json)
        return EXIT_CONFLICT
    except (BundleError, BundleFileError, BundleImportError) as error:
        _emit_error(str(error), json_output=args.json)
        return EXIT_BUNDLE
    except (
        FrogImportError,
        FrogParityError,
        FrogPlanningError,
        FrogPromotionError,
        FrogReceiptError,
        FrogTaskClaimError,
        FrogTaskImportError,
    ) as error:
        _emit_error(str(error), json_output=args.json)
        return EXIT_INVALID
    except PlanImportDriftError as error:
        _emit_source_plan_drift(
            str(error), plan_drift_to_payload(error.drift), json_output=args.json
        )
        return EXIT_INVALID
    except (JsonlLedgerError, LedgerServiceError, NostoiVerifierError) as error:
        _emit_error(str(error), json_output=args.json)
        return EXIT_LEDGER
    except (
        ChangeBindingError,
        ChangeSetError,
        ClaimServiceError,
        LifecycleError,
        LocalGitError,
        ScopeError,
        TaskError,
        TaskClaimError,
        TaskCompletionError,
        TaskReconciliationError,
        TaskPlanningError,
        TaskServiceError,
        RuntimeRegistryError,
        RuntimeWorkerError,
        WorkspaceError,
        EvidenceRunnerError,
        LocalWorkflowError,
        PlanImportError,
        ValueError,
        WeftPlanError,
    ) as error:
        _emit_error(str(error), json_output=args.json)
        return EXIT_INVALID
    parser.error("unsupported command")
    return EXIT_INVALID


def _create_changeset(
    args: argparse.Namespace,
    workspace: WorkspaceService,
) -> dict[str, Any]:
    scopes = tuple(Scope.parse(value) for value in args.scope)
    timestamp = _now()
    binding = workspace.create_change_set(
        id=args.id or new_id("chg", at=timestamp),
        goal=args.goal,
        base_revision=args.base,
        scopes=scopes,
        created_at=timestamp,
    )
    return binding_to_payload(binding)


def _ledger_path(override: str | None, repository_id: str) -> Path:
    if override:
        return Path(override).resolve()
    if not repository_id.startswith("git:"):
        raise ChangeBindingError("local repository identity cannot select a ledger")
    return Path(repository_id.removeprefix("git:")) / "weftmark" / "ledger.jsonl"


def _emit(payload: dict[str, Any], *, json_output: bool, action: str | None = None) -> None:
    if json_output:
        print(json.dumps({"ok": True, "changeset": payload}, sort_keys=True))
        return
    prefix = paint(f"{action} ", "dim") if action else ""
    print(f"{prefix}{payload['id']}  {status_paint(payload['state'])}")
    print(f"  goal: {payload['goal']}")
    print(f"  branch: {payload['branch']}")
    print(f"  base: {payload['base_sha']}")
    print(f"  head: {payload['head_sha']}")
    print("  scopes: " + ", ".join(f"{scope['kind']}:{scope['key']}" for scope in payload["scopes"]))


def _emit_task(
    payload: dict[str, Any], *, json_output: bool, action: str | None = None
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "task": payload}, sort_keys=True))
        return
    prefix = paint(f"{action} ", "dim") if action else ""
    print(
        f"{prefix}{payload['id']}  {status_paint(payload['state'])}  "
        f"{paint(payload['priority'], 'bright_cyan')}"
    )
    print(f"  title: {payload['title']}")
    print(
        "  scopes: "
        + (
            ", ".join(
                f"{scope['kind']}:{scope['key']}" for scope in payload["scopes"]
            )
            or "(none)"
        )
    )


def _emit_task_list(payloads: list[dict[str, Any]], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "tasks": payloads}, sort_keys=True))
        return
    if not payloads:
        print("no native tasks")
        return
    for payload in payloads:
        print(
            f"{payload['id']}  {status_paint(payload['state'])}  "
            f"{payload['priority']}  {payload['title']}"
        )


def _emit_native_task_selection(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "task_selection": payload}, sort_keys=True))
        return
    print(f"{payload['eligible']} eligible of {payload['considered']} considered")
    if not payload["tasks"]:
        print("no dependency-eligible native tasks")
    for value in payload["tasks"]:
        task = value["task"]
        print(
            f"{task['id']}  {task['priority']}  {task['state']}  {task['title']}"
        )
    if payload["skipped"]:
        print("  skipped:")
        shown = payload["skipped"][:5]
        for value in shown:
            print(f"    {value['id']}: " + "; ".join(value["reasons"]))
        remaining = payload["skipped_count"] - len(shown)
        if remaining:
            print(f"    ... and {remaining} more")
    print("  advisory only; acquire a Change Set claim before editing")


def _emit_native_task_claim(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "task_claim": payload}, sort_keys=True))
        return
    action = "claimed" if payload["claimed"] else "already claimed"
    print(
        f"{action} {payload['task_id']}  {payload['change_set']['id']}  "
        f"{payload['claim']['id']}"
    )
    print(f"  expires: {payload['claim']['locks'][0]['expires_at']}")
    print(
        "  scopes: "
        + ", ".join(
            f"{lock['scope']['kind']}:{lock['scope']['key']}"
            for lock in payload["claim"]["locks"]
        )
    )


def _emit_native_task_completion(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "task_completion": payload}, sort_keys=True))
        return
    action = "completed" if payload["completed"] else "already completed"
    print(f"{action} {payload['task_id']}  {payload['change_set_id']}")
    print(f"  review: {payload['review_id']}  head: {payload['head_sha']}")
    if payload.get("claim_state") == "expired":
        print(f"  claim: {payload['claim_id']}  expired; nobody claimed its scopes before the merge")
    else:
        print(f"  claim: {payload['claim_id']}  released:{payload['claim_released']}")


def _emit_native_task_reconciliation(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "task_reconciliation": payload}, sort_keys=True))
        return
    action = "reconciled" if payload["reconciled"] else "already reconciled"
    print(f"{action} {payload['task_id']}  {payload['change_set_id']}")
    print(f"  review: {payload['review_id']}  head: {payload['head_sha']}")
    print(f"  merged into: {payload['target_ref']} ({payload['target_sha']})")


def _emit_source_plan_inspection(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "source_plan_inspection": payload}, sort_keys=True))
        return
    print(
        f"source plan {payload['source_label']}  {payload['status']}  "
        f"{payload['source_digest']}"
    )
    print(f"  authority: {payload['authority']}")
    if payload["drift"] is not None:
        _print_source_plan_drift(payload["drift"])


def _emit_source_plan_import(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "source_plan_import": payload}, sort_keys=True))
        return
    action = "imported" if payload["imported"] else "already imported"
    print(f"{action} {payload['source_label']}  {payload['source_digest']}")
    print(
        f"  tasks created:{len(payload['created_tasks'])} "
        f"existing:{len(payload['existing_tasks'])} "
        f"terminal source-only:{len(payload['skipped_terminal_tasks'])}"
    )
    print(f"  authority: {payload['authority']}")


def _emit_source_plan_drift(
    message: str, payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(
            json.dumps(
                {"ok": False, "error": message, "source_plan_drift": payload},
                sort_keys=True,
            )
        )
        return
    print(f"error: {message}", file=sys.stderr)
    _print_source_plan_drift(payload, stream=sys.stderr)


def _print_source_plan_drift(
    payload: Mapping[str, Any], *, stream: Any = sys.stdout
) -> None:
    print(
        f"  digest: {payload['previous_digest']} -> {payload['current_digest']}",
        file=stream,
    )
    for key in (
        "added_tasks",
        "removed_tasks",
        "changed_tasks",
        "added_files",
        "removed_files",
        "changed_files",
    ):
        values = payload[key]
        if values:
            print(f"  {key.replace('_', ' ')}: {', '.join(values)}", file=stream)


def _emit_runtime_worker(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "runtime_worker": payload}, sort_keys=True))
        return
    print(f"{payload['task_id']}  {payload['provider']}  {payload['state']}")
    print(f"  change set: {payload['change_set_id']}")


def _emit_task_relation(
    payload: dict[str, Any],
    *,
    relation: str,
    created: bool,
    json_output: bool,
) -> None:
    if json_output:
        print(
            json.dumps(
                {"ok": True, relation: payload, "created": created}, sort_keys=True
            )
        )
        return
    action = "created" if created else "already exists"
    print(f"{action} {relation}")
    if relation == "dependency":
        print(f"  {payload['task_id']} depends on {payload['depends_on_task_id']}")
    else:
        print(
            f"  {payload['first_task_id']} conflicts with "
            f"{payload['second_task_id']}: {payload['reason']}"
        )


def _emit_task_relation_list(
    payloads: list[dict[str, Any]], *, relation: str, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, relation: payloads}, sort_keys=True))
        return
    if not payloads:
        print(f"no task {relation}")
        return
    for payload in payloads:
        if relation == "dependencies":
            print(f"{payload['task_id']} -> {payload['depends_on_task_id']}")
        else:
            print(
                f"{payload['first_task_id']} x {payload['second_task_id']}  "
                f"{payload['reason']}"
            )


def _emit_list(payloads: list[dict[str, Any]], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "changesets": payloads}, sort_keys=True))
        return
    if not payloads:
        print("no Change Sets")
        return
    for payload in payloads:
        print(f"{payload['id']}  {payload['state']}  {payload['branch']}  {payload['goal']}")


def _emit_status(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "status": payload}, sort_keys=True))
        return
    counts = payload["counts"]
    print(
        f"{counts['change_sets']} Change Sets  "
        f"{counts['active_claims']} active claims  "
        f"{counts['expired_claims']} expired  "
        f"{counts['released_claims']} released"
    )
    if not payload["change_sets"]:
        print("no Change Sets")
        return
    for value in payload["change_sets"]:
        dirty = f"  dirty:{len(value['dirty_paths'])}" if value["dirty_paths"] else ""
        claims = ",".join(value["active_claim_ids"]) or "unclaimed"
        evidence = value["evidence"]
        print(
            f"{value['id']}  {value['lifecycle_state']}  {value['readiness']}  "
            f"claim:{claims}  evidence:{evidence['current']}/{evidence['total']}"
            f"{dirty}"
        )
        print(f"  observed head: {value['observed_head_sha']}  {value['observed_at']}")


def _emit_bundle_file(
    path: Path,
    *,
    digest: str,
    change_set_id: str,
    json_output: bool,
) -> None:
    payload = {
        "path": str(path),
        "digest": digest,
        "change_set_id": change_set_id,
    }
    if json_output:
        print(json.dumps({"ok": True, "bundle": payload}, sort_keys=True))
        return
    print(f"exported {change_set_id}  {digest}")
    print(f"  path: {path}")


def _emit_bundle_verification(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "verification": payload}, sort_keys=True))
        return
    counts = payload["counts"]
    print(f"verified {payload['change_set_id']}  {payload['digest']}")
    print(
        f"  claims:{counts['claims']} evidence:{counts['evidence']} "
        f"reviews:{counts['reviews']} handoffs:{counts['handoffs']}"
    )


def _emit_bundle_import(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "import": payload}, sort_keys=True))
        return
    action = "imported" if payload["imported"] else "already imported"
    print(f"{action} {payload['change_set_id']}  {payload['digest']}")
    print(f"  ledger sequence: {payload['sequence']}")


def _emit_bundle_import_list(
    payloads: list[dict[str, Any]], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "imports": payloads}, sort_keys=True))
        return
    if not payloads:
        print("no imported bundles")
        return
    for payload in payloads:
        print(
            f"{payload['change_set_id']}  {payload['digest']}  "
            f"{payload['imported_at']}"
        )


def _emit_frog_receipt_result(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "frog_import": payload}, sort_keys=True))
        return
    action = "imported" if payload["imported"] else "already imported"
    print(f"{action} {payload['source_label']}  {payload['digest']}")
    print(f"  tasks:{payload['counts'].get('tasks', 0)}  sequence:{payload['sequence']}")


def _emit_frog_receipt_list(
    payloads: list[dict[str, Any]], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "frog_snapshots": payloads}, sort_keys=True))
        return
    if not payloads:
        print("no Frog snapshots")
        return
    for payload in payloads:
        _emit_frog_receipt_summary(payload)


def _emit_frog_receipt_summary(payload: dict[str, Any]) -> None:
    print(f"{payload['source_label']}  {payload['digest']}")
    print(
        f"  captured:{payload['captured_at']}  "
        f"tasks:{payload['counts'].get('tasks', 0)}  "
        f"locks:{payload['counts'].get('locks', 0)}"
    )


def _emit_frog_task_list(
    payloads: list[Mapping[str, Any]], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "frog_tasks": payloads}, sort_keys=True))
        return
    if not payloads:
        print("no matching Frog tasks")
        return
    for payload in payloads:
        print(
            f"{payload['slug']}  {payload['workflow_status']}  "
            f"{payload['priority']}  {payload['title']}"
        )


def _emit_frog_parity(payload: dict[str, Any], *, json_output: bool) -> None:
    ready = payload["cutover_ready"]
    failing = [
        check["id"] for check in payload["checks"]
        if check["required"] and check["classification"] != "match"
    ]
    if json_output:
        body: dict[str, Any] = {"ok": ready, "frog_parity": payload}
        if not ready:
            body.update(_failure_fields(
                f"Parity for {payload['source']['digest']} has unresolved required checks: "
                f"{', '.join(failing) or 'see frog parity output'}.",
                "FROG_CUTOVER_BLOCKED",
                f"Parity for {payload['source']['digest']} has unresolved required checks: "
                f"{', '.join(failing) or 'see frog parity output'}.",
                "Inspect 'weftmark frog parity <digest>' and satisfy the listed checks "
                "before retiring any Frog write path.",
            ))
        print(json.dumps(body, sort_keys=True))
        return
    readiness = "cutover ready" if ready else "cutover blocked"
    print(f"{readiness}  {payload['source']['label']}  {payload['source']['digest']}")
    for check in payload["checks"]:
        print(
            f"  {check['classification']}: {check['id']} - {check['summary']}"
        )
    if not ready:
        _emit_error(
            f"Parity for {payload['source']['digest']} has unresolved required checks: "
            f"{', '.join(failing) or 'see above'}.",
            json_output=False,
            code="FROG_CUTOVER_BLOCKED",
            remediation="Satisfy the listed checks before retiring any Frog write path.",
        )


def _emit_frog_promotion(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "frog_promotion": payload}, sort_keys=True))
        return
    action = "promoted" if payload["promoted"] else "already promoted"
    change_set = payload["change_set"]
    print(f"{action} {payload['source_task_slug']}  {change_set['id']}")
    print(f"  source snapshot: {payload['source_snapshot_digest']}")
    print(f"  source repo: {payload['source_repo_path']}")
    print(
        "  local scopes: "
        + ", ".join(
            f"{scope['kind']}:{scope['key']}" for scope in change_set["scopes"]
        )
    )


def _parse_frog_import_scopes(
    raw_scopes: Sequence[str], task_slugs: Sequence[str]
) -> dict[str, tuple[Scope, ...]]:
    selected = set(task_slugs)
    by_task: dict[str, list[Scope]] = {}
    for raw in raw_scopes:
        slug, sep, scope_text = raw.partition("=")
        if not sep or not slug.strip() or not scope_text.strip():
            raise FrogTaskImportError(
                f"--scope must look like TASK_SLUG=SCOPE, got: {raw!r}"
            )
        slug = slug.strip()
        if slug not in selected:
            raise FrogTaskImportError(
                f"--scope names task {slug!r} which is not selected with --task"
            )
        by_task.setdefault(slug, []).append(Scope.parse(scope_text.strip()))
    return {slug: tuple(values) for slug, values in by_task.items()}


def _emit_frog_task_import(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "frog_task_import": payload}, sort_keys=True))
        return
    action = "imported" if payload["imported"] else "already imported"
    print(f"{action} {payload['source_label']}  {payload['source_snapshot_digest']}")
    if payload["created_tasks"]:
        print("  tasks: created " + ", ".join(payload["created_tasks"]))
    else:
        print("  tasks: created none")
    if payload["existing_tasks"]:
        print("  tasks: existing " + ", ".join(payload["existing_tasks"]))
    if payload["skipped_terminal_tasks"]:
        print("  skipped (terminal): " + ", ".join(payload["skipped_terminal_tasks"]))
    if payload["created_dependencies"]:
        print(
            "  dependencies: "
            + ", ".join(f"{a}->{b}" for a, b in payload["created_dependencies"])
        )
    if payload["created_conflicts"]:
        print(
            "  conflicts: "
            + ", ".join(f"{a}<->{b}" for a, b in payload["created_conflicts"])
        )


def _emit_frog_task_selection(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "frog_task_selection": payload}, sort_keys=True))
        return
    print(
        f"{payload['eligible']} eligible of {payload['considered']} considered  "
        f"source:{payload['source_label']}"
    )
    if not payload["tasks"]:
        print("no dependency-eligible imported tasks")
    for value in payload["tasks"]:
        task = value["task"]
        print(
            f"{task['slug']}  {task.get('priority') or '-'}  "
            f"{task.get('workflow_status') or '-'}  {task['title']}"
        )
    ignored = payload["ignored_observations"]
    print(
        f"  advisory only; ignored imported authority: "
        f"{ignored['locks']} locks, {ignored['assignments']} assignments"
    )
    if payload["skipped"]:
        print("  skipped:")
        shown = payload["skipped"][:5]
        for value in shown:
            print(
                f"    {value['slug']}: " + "; ".join(value["reasons"])
            )
        remaining = payload["skipped_count"] - len(shown)
        if remaining:
            print(f"    ... and {remaining} more")


def _emit_frog_task_claim(
    payload: dict[str, Any], *, json_output: bool
) -> None:
    if json_output:
        print(json.dumps({"ok": True, "frog_task_claim": payload}, sort_keys=True))
        return
    action = "claimed" if payload["claimed"] else "already claimed"
    promotion = payload["promotion"]
    claim = payload["claim"]
    print(
        f"{action} {promotion['source_task_slug']}  "
        f"{promotion['change_set']['id']}  {claim['id']}"
    )
    print(f"  expires: {claim['locks'][0]['expires_at']}")
    print(
        "  local scopes: "
        + ", ".join(
            f"{lock['scope']['kind']}:{lock['scope']['key']}"
            for lock in claim["locks"]
        )
    )


def _emit_claim(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "claim": payload}, sort_keys=True))
        return
    print(
        f"{payload['id']}  {payload['effective_state']}  "
        f"{payload['change_set_id']}  {payload['agent_id']}/{payload['session_id']}"
    )
    print(f"  expires: {payload['locks'][0]['expires_at']}")
    print(
        "  scopes: "
        + ", ".join(
            f"{lock['scope']['kind']}:{lock['scope']['key']}"
            for lock in payload["locks"]
        )
    )


def _emit_claim_list(payloads: list[dict[str, Any]], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "claims": payloads}, sort_keys=True))
        return
    if not payloads:
        print("no claims")
        return
    for payload in payloads:
        print(
            f"{payload['id']}  {payload['effective_state']}  "
            f"{payload['change_set_id']}  {payload['agent_id']}"
        )


def _failure_fields(
    message: str,
    code: str | None,
    remediation: str | None,
    record: dict[str, Any] | None,
) -> dict[str, Any]:
    """Additive fields shared by every failure envelope; safe for old clients."""
    fields: dict[str, Any] = {"error": message}
    if code:
        fields["code"] = code
    if remediation:
        fields["remediation"] = remediation
    if record:
        fields["record"] = record
    return fields


def _emit_error(
    message: str,
    *,
    json_output: bool,
    code: str | None = None,
    remediation: str | None = None,
    record: dict[str, Any] | None = None,
) -> None:
    fields = _failure_fields(message, code, remediation, record)
    if json_output:
        json_line({"ok": False, **fields})
    else:
        prefix = paint("error:", "bold", "red", stream=sys.stderr)
        label = f" {code}" if code else ""
        next_step = f" NEXT: {remediation}" if remediation else ""
        print(f"{prefix}{label} {message}{next_step}", file=sys.stderr)


def _emit_scope(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": payload["is_within_scope"], "scope_audit": payload}, sort_keys=True))
        return
    status = "within scope" if payload["is_within_scope"] else "scope drift"
    print(f"{payload['change_set_id']}  {status}")
    print("  actual paths: " + (", ".join(payload["actual_paths"]) or "(none)"))
    for finding in payload["findings"]:
        print(f"  BLOCKING {finding['scope']['kind']}:{finding['scope']['key']}  {finding['rationale']}")


def _emit_evidence(
    payload: dict[str, Any],
    *,
    json_output: bool,
    failure: dict[str, Any] | None = None,
) -> None:
    if json_output:
        body: dict[str, Any] = {
            "ok": payload["state"] == "passed", "evidence": payload
        }
        if failure:
            body.update(_failure_fields(
                failure["message"],
                failure.get("code"),
                failure.get("remediation"),
                failure.get("record"),
            ))
        print(json.dumps(body, sort_keys=True))
        return
    state = paint(payload["state"], *status_styles(payload["state"]))
    print(f"{payload['id']}  {payload['kind']}  {state}")
    print(f"  change set: {payload['subject']['id']}")
    producer = payload.get("producer") or {}
    if producer.get("id"):
        # The worker that recorded this proof — e.g. sylvae:run/<id> or
        # opencode:session/<id>. WeftMark keeps the id opaque; a consumer
        # resolves the namespace into a runtime link.
        print(f"  producer: {producer.get('kind', '')}  {producer['id']}")
    print(f"  commit: {payload['bound_commit_sha']}")
    print(f"  duration: {payload['duration_seconds']:.3f}s")
    if payload["detail"]:
        print(f"  detail: {payload['detail']}")
    if failure:
        _emit_error(
            failure["message"],
            json_output=False,
            code=failure.get("code"),
            remediation=failure.get("remediation"),
        )


def _emit_evidence_list(payloads: list[dict[str, Any]], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "evidence": payloads}, sort_keys=True))
        return
    if not payloads:
        print("no evidence")
        return
    for payload in payloads:
        state = paint(payload["state"], *status_styles(payload["state"]))
        producer_id = (payload.get("producer") or {}).get("id", "")
        print(
            f"{payload['id']}  {payload['kind']}  {state}  "
            f"{payload['subject']['id']}  {producer_id}"
        )


def _emit_review(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": payload["is_releasable"], "review": payload}, sort_keys=True))
        return
    decision = payload["decision"]
    outcome = paint(decision["outcome"], *status_styles(decision["outcome"]))
    print(f"{decision['id']}  {outcome}  {decision['head_sha']}")
    for explanation in payload["explanations"]:
        print(f"  {explanation}")


def _emit_review_list(payloads: list[dict[str, Any]], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "reviews": payloads}, sort_keys=True))
        return
    if not payloads:
        print("no reviews")
        return
    for payload in payloads:
        decision = payload["decision"]
        outcome = paint(decision["outcome"], *status_styles(decision["outcome"]))
        print(f"{decision['id']}  {outcome}  {decision['change_set_id']}")


def _emit_handoff(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "handoff": payload}, sort_keys=True))
        return
    print(f"{payload['id']}  generation {payload['generation']}  {payload['head_sha']}")
    print(f"  task: {payload['task_id']}")
    print(f"  next: {payload['next_action']}")
    if payload["intended_receiver_id"]:
        print(f"  receiver: {payload['intended_receiver_id']}")


def _emit_handoff_list(payloads: list[dict[str, Any]], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps({"ok": True, "handoffs": payloads}, sort_keys=True))
        return
    if not payloads:
        print("no handoffs")
        return
    for payload in payloads:
        print(f"{payload['id']}  gen {payload['generation']}  {payload['change_set_id']}  {payload['next_action']}")


if __name__ == "__main__":
    raise SystemExit(main())
