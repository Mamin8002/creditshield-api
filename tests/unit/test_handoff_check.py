from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import handoff_check as handoff


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, text=True, capture_output=True, check=True)
    return result.stdout.strip()


def _repository(root: Path) -> Path:
    root.mkdir()
    _git(root, "init", "-b", handoff.EXPECTED_BRANCH)
    _git(root, "config", "user.name", handoff.EXPECTED_NAME)
    _git(root, "config", "user.email", handoff.EXPECTED_EMAIL)
    (root / "tracked.txt").write_text("clean\n", encoding="utf-8")
    _git(root, "add", "tracked.txt")
    _git(root, "commit", "-m", "initial")
    _git(root, "remote", "add", "origin", handoff.EXPECTED_REMOTE)
    _git(root, "update-ref", "refs/remotes/origin/" + handoff.EXPECTED_BRANCH, "HEAD")
    _git(root, "branch", "--set-upstream-to", "origin/" + handoff.EXPECTED_BRANCH)
    return root


def _mock_github(
    monkeypatch: pytest.MonkeyPatch, *, checks: list[dict[str, str | None]] | None = None
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/gh")
    original_run = handoff._run

    def run(
        _root: Path, args: list[str], *, input_text: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        if args[0] != "gh":
            return original_run(_root, args, input_text=input_text)
        if args[:3] == ["gh", "auth", "status"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:3] == ["gh", "api", "user"]:
            return subprocess.CompletedProcess(args, 0, "mamin8002\n", "")
        if args[:3] == ["gh", "api", f"repos/{handoff.REPOSITORY}"]:
            if args[-1:] == [".default_branch"]:
                return subprocess.CompletedProcess(args, 0, "main\n", "")
            return subprocess.CompletedProcess(args, 0, "true\n", "")
        if args[:2] == ["gh", "pr"]:
            sha = _git(_root, "rev-parse", "HEAD")
            return subprocess.CompletedProcess(
                args,
                0,
                json.dumps(
                    [
                        {
                            "number": 1,
                            "headRefOid": sha,
                            "headRefName": handoff.EXPECTED_BRANCH,
                            "baseRefName": "main",
                            "url": "https://github.com/example/pr/1",
                        }
                    ]
                ),
                "",
            )
        if args[:2] == ["gh", "api"] and args[2].startswith(f"repos/{handoff.REPOSITORY}/commits/"):
            return subprocess.CompletedProcess(
                args,
                0,
                json.dumps(
                    checks
                    if checks is not None
                    else [{"status": "completed", "conclusion": "success"}]
                ),
                "",
            )
        raise AssertionError(f"unexpected gh command: {args}")

    monkeypatch.setattr(handoff, "_run", run)


def test_clean_repository_passes_with_exact_identity_branch_remote_and_ci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repository(tmp_path / "repo")
    _mock_github(monkeypatch)
    report = handoff.build_report(root)

    assert report["result"] == "PASS"
    assert all(check["status"] == "PASS" for check in report["checks"].values())


def test_dirty_tree_fails_even_when_only_tracked_file_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repository(tmp_path / "repo")
    (root / "tracked.txt").write_text("changed\n", encoding="utf-8")
    _mock_github(monkeypatch)

    report = handoff.build_report(root)

    assert report["checks"]["clean_tree"]["status"] == "FAIL"


@pytest.mark.parametrize(
    "filename,content",
    [
        ("dataset.csv", "x\n"),
        (".env", "SAFE\n"),
        ("client.p12", "synthetic certificate\n"),
        ("client.pfx", "synthetic certificate\n"),
        ("state.sqlite3", "synthetic database\n"),
        ("state.db", "synthetic database\n"),
        ("weights.pt", "synthetic model\n"),
        ("weights.pth", "synthetic model\n"),
        ("weights.ckpt", "synthetic model\n"),
        ("weights.pkl", "synthetic model\n"),
        ("weights.joblib", "synthetic model\n"),
        ("notes.txt", "GITHUB_TOKEN=" + "ghp_" + "abcdefghijklmnopqrstuvwxyz123456\n"),
    ],
)
def test_forbidden_staged_or_untracked_assets_and_secrets_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filename: str, content: str
) -> None:
    root = _repository(tmp_path / "repo")
    (root / filename).write_text(content, encoding="utf-8")
    _mock_github(monkeypatch)

    report = handoff.build_report(root)

    assert report["checks"]["no_forbidden_assets_or_secrets"]["status"] == "FAIL"


def test_unstaged_secret_in_tracked_file_is_detected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repository(tmp_path / "repo")
    secret = "GITHUB_TOKEN=" + "ghp_" + "abcdefghijklmnopqrstuvwxyz123456\n"
    (root / "tracked.txt").write_text(secret, encoding="utf-8")
    _mock_github(monkeypatch)

    report = handoff.build_report(root)

    assert "tracked.txt" in handoff._changed_paths(root)
    assert report["checks"]["no_forbidden_assets_or_secrets"]["status"] == "FAIL"


def test_changed_paths_include_staged_unstaged_and_untracked_files(tmp_path: Path) -> None:
    root = _repository(tmp_path / "repo")
    (root / "staged.txt").write_text("staged change\n", encoding="utf-8")
    _git(root, "add", "staged.txt")
    (root / "tracked.txt").write_text("unstaged change\n", encoding="utf-8")
    (root / "new.txt").write_text("untracked\n", encoding="utf-8")

    assert handoff._changed_paths(root) == {"staged.txt", "tracked.txt", "new.txt"}


def test_tracked_file_scans_both_index_and_working_tree_bytes(tmp_path: Path) -> None:
    root = _repository(tmp_path / "repo")
    staged_secret = b"GITHUB_TOKEN=ghp_" + b"abcdefghijklmnopqrstuvwxyz123456\n"
    working_secret = b"api_key=" + b"abcdefghijklmnopqrstuvwxyz1234567890\n"
    (root / "tracked.txt").write_bytes(staged_secret)
    _git(root, "add", "tracked.txt")
    (root / "tracked.txt").write_bytes(working_secret)

    contents, scan_limit_exceeded = handoff._content_for_path(root, "tracked.txt")

    assert not scan_limit_exceeded
    assert len(contents) == 2
    assert staged_secret in contents
    assert working_secret in contents


def test_symlink_escape_is_not_followed_during_secret_scan(
    tmp_path: Path,
) -> None:
    root = _repository(tmp_path / "repo")
    external = tmp_path / "outside-secret.txt"
    external.write_text(
        "GITHUB_TOKEN=" + "ghp_" + "abcdefghijklmnopqrstuvwxyz123456\n",
        encoding="utf-8",
    )
    (root / "external.txt").symlink_to(external)

    findings = handoff._forbidden_findings(root)

    assert "external.txt" in handoff._changed_paths(root)
    assert findings == []
    (root / "external-dir").symlink_to(tmp_path, target_is_directory=True)
    nested_content, nested_limit_exceeded = handoff._working_tree_content_for_path(
        root, "external-dir/outside-secret.txt"
    )
    assert nested_content is None
    assert not nested_limit_exceeded


def test_oversized_index_blob_is_not_read_and_fails_closed(tmp_path: Path) -> None:
    root = _repository(tmp_path / "repo")
    (root / "tracked.txt").write_bytes(b"x" * (handoff.MAX_CONTENT_BYTES + 1))
    _git(root, "add", "tracked.txt")
    (root / "tracked.txt").write_text("safe working tree copy\n", encoding="utf-8")

    contents, scan_limit_exceeded = handoff._content_for_path(root, "tracked.txt")

    assert scan_limit_exceeded
    assert contents == [b"safe working tree copy\n"]


def test_missing_gh_marks_github_checks_blocked_and_exits_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repository(tmp_path / "repo")
    monkeypatch.setattr(shutil, "which", lambda _name: None)

    report = handoff.build_report(root)

    assert report["result"] == "FAIL"
    assert {
        report["checks"][key]["status"]
        for key in ("github_login", "github_push_permission", "open_pr", "ci_exact_sha")
    } == {"BLOCKED"}


def test_non_success_ci_conclusion_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repository(tmp_path / "repo")
    _mock_github(monkeypatch, checks=[{"status": "completed", "conclusion": "failure"}])

    report = handoff.build_report(root)

    assert report["checks"]["ci_exact_sha"]["status"] == "FAIL"


def test_open_pr_with_different_head_sha_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repository(tmp_path / "repo")
    _mock_github(monkeypatch)
    original_run = handoff._run

    def run(
        repo: Path, args: list[str], *, input_text: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        if args[:2] == ["gh", "pr"]:
            return subprocess.CompletedProcess(
                args,
                0,
                json.dumps(
                    [
                        {
                            "number": 1,
                            "headRefOid": "0" * 40,
                            "headRefName": handoff.EXPECTED_BRANCH,
                            "baseRefName": "main",
                            "url": "https://example.test/pr/1",
                        }
                    ]
                ),
                "",
            )
        return original_run(repo, args, input_text=input_text)

    monkeypatch.setattr(handoff, "_run", run)

    report = handoff.build_report(root)

    assert report["checks"]["open_pr"]["status"] == "FAIL"


def test_open_pr_whose_base_equals_working_branch_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repository(tmp_path / "repo")
    _mock_github(monkeypatch)
    original_run = handoff._run

    def run(
        repo: Path, args: list[str], *, input_text: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        if args[:2] == ["gh", "pr"]:
            sha = _git(repo, "rev-parse", "HEAD")
            return subprocess.CompletedProcess(
                args,
                0,
                json.dumps(
                    [
                        {
                            "number": 1,
                            "headRefOid": sha,
                            "headRefName": handoff.EXPECTED_BRANCH,
                            "baseRefName": handoff.EXPECTED_BRANCH,
                            "url": "https://example.test/pr/1",
                        }
                    ]
                ),
                "",
            )
        return original_run(repo, args, input_text=input_text)

    monkeypatch.setattr(handoff, "_run", run)

    report = handoff.build_report(root)

    assert report["checks"]["open_pr"]["status"] == "FAIL"
    assert "equals the working head branch" in report["checks"]["open_pr"]["detail"]


@pytest.mark.parametrize(
    "direction,expected", [("ahead", "ahead=1, behind=0"), ("behind", "ahead=0, behind=1")]
)
def test_upstream_divergence_fails_when_local_branch_is_ahead_or_behind(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    direction: str,
    expected: str,
) -> None:
    root = _repository(tmp_path / "repo")
    if direction == "ahead":
        (root / "local-only.txt").write_text("local\n", encoding="utf-8")
        _git(root, "add", "local-only.txt")
        _git(root, "commit", "-m", "local ahead")
    else:
        base = _git(root, "rev-parse", "HEAD")
        tree = _git(root, "rev-parse", "HEAD^{tree}")
        remote_commit = _git(root, "commit-tree", tree, "-p", base, "-m", "upstream ahead")
        _git(root, "update-ref", f"refs/remotes/origin/{handoff.EXPECTED_BRANCH}", remote_commit)
    _mock_github(monkeypatch)

    report = handoff.build_report(root)

    assert report["checks"]["upstream_divergence"]["status"] == "FAIL"
    assert expected in report["checks"]["upstream_divergence"]["detail"]


def test_in_progress_ci_is_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repository(tmp_path / "repo")
    _mock_github(monkeypatch, checks=[{"status": "in_progress", "conclusion": None}])

    report = handoff.build_report(root)

    assert report["checks"]["ci_exact_sha"]["status"] == "BLOCKED"


def test_wrong_git_author_identity_fails(tmp_path: Path) -> None:
    root = _repository(tmp_path / "repo")
    _git(root, "config", "user.name", "someone-else")

    assert handoff._identity(root, "AUTHOR")["status"] == "FAIL"


def test_json_cli_returns_nonzero_when_mandatory_checks_are_blocked(tmp_path: Path) -> None:
    root = _repository(tmp_path / "repo")
    result = subprocess.run(
        [sys.executable, str(handoff.ROOT / "scripts/handoff_check.py"), "--repo", str(root)],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode != 0
    report = json.loads(result.stdout)
    assert report["criterion_id"] == "SUP-012"
    assert report["head_sha"] == _git(root, "rev-parse", "HEAD")
