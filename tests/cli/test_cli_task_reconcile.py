from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from weftmark.cli.main import main


def git(path: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(path), *args),
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def command(repo: Path, *args: str) -> list[str]:
    return ["--repo", str(repo), "--json", *args]


def ok(repo: Path, capsys, *args: str) -> dict:
    assert main(command(repo, *args)) == 0, capsys.readouterr().out
    return json.loads(capsys.readouterr().out)


def test_native_task_reconcile_cli_closes_unclaimed_merged_work(
    tmp_path: Path, capsys
) -> None:
    repo = tmp_path
    git(repo, "init", "--initial-branch=main")
    git(repo, "config", "user.name", "WeftMark Tests")
    git(repo, "config", "user.email", "weftmark@example.invalid")
    git(repo, "commit", "--allow-empty", "-m", "base")
    ok(
        repo, capsys,
        "task", "create", "legacy-work",
        "--title", "Legacy work",
        "--why", "merged before native claims",
        "--what", "close against the real merge",
        "--scope", "file:src/**",
    )
    ok(repo, capsys, "task", "transition", "legacy-work", "in_progress", "--reason", "started")
    ok(
        repo, capsys,
        "changeset", "create", "legacy-cs",
        "--goal", "legacy work",
        "--scope", "file:src/app.py",
    )
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("work\n", encoding="utf-8")
    git(repo, "add", "src/app.py")
    git(repo, "commit", "-m", "legacy work")
    head = git(repo, "rev-parse", "HEAD")
    ok(repo, capsys, "changeset", "refresh", "legacy-cs")

    reconcile = command(
        repo,
        "task", "reconcile", "legacy-work",
        "--changeset-id", "legacy-cs",
        "--target-ref", "main",
        "--actor", "operator",
        "--reason", "merged as PR #1",
    )
    assert main(reconcile) == 2
    assert "transitioned to merged" in json.loads(capsys.readouterr().out)["error"]

    ok(
        repo, capsys,
        "evidence", "run", "legacy-cs", "--id", "legacy-ev",
        "--command", sys.executable, "-c", "pass",
    )
    ok(repo, capsys, "review", "create", "legacy-cs", "--id", "legacy-review")
    for state in ("review", "merged"):
        ok(repo, capsys, "changeset", "transition", "legacy-cs", state)

    assert main(reconcile) == 0
    payload = json.loads(capsys.readouterr().out)["task_reconciliation"]
    assert payload["reconciled"] is True
    assert payload["review_id"] == "legacy-review"
    assert payload["head_sha"] == payload["target_sha"] == head
    assert payload["task"]["state"] == "done"

    assert main(reconcile) == 0
    assert json.loads(capsys.readouterr().out)["task_reconciliation"]["reconciled"] is False

    shown = ok(repo, capsys, "task", "show", "legacy-work")
    assert shown["task"]["state"] == "done"

    assert main(["--repo", str(repo), *reconcile[3:]]) == 0
    assert capsys.readouterr().out.startswith("already reconciled legacy-work  legacy-cs")
