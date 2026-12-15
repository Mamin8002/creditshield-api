"""Read-only SUP-012 Git/GitHub handoff validator."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

EXPECTED_NAME = "mamin8002"
EXPECTED_EMAIL = "mamin8002@yandex.ru"
EXPECTED_BRANCH = "feat/creditshield-explanations"
EXPECTED_REMOTE = "https://github.com/Mamin8002/creditshield-api.git"
REPOSITORY = "Mamin8002/creditshield-api"
ROOT = Path(__file__).resolve().parents[1]
MAX_CONTENT_BYTES = 2_000_000
SECRET_PATTERNS = (
    re.compile(rb"gh[pousr]_[A-Za-z0-9_]{20,}"),
    re.compile(rb"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(
        rb"(?i)(?:api[_-]?key|password|secret|token)\s*[:=]\s*['\"]?"
        rb"[A-Za-z0-9_+/=]{24,}"
    ),
)
FORBIDDEN_NAMES = (
    re.compile(r"(^|/)(\.env|\.env\..+)$", re.IGNORECASE),
    re.compile(
        r"\.(?:zip|7z|rar|tar|gz|tgz|bz2|xz|csv|xls|xlsx|xlsm|ods|parquet|gguf|"
        r"safetensors|onnx|h5|keras|ckpt|bin|pt|pth|pkl|pickle|joblib|p12|pfx|"
        r"sqlite|sqlite3|db|log)$",
        re.IGNORECASE,
    ),
    re.compile(
        r"(^|/)(?:artifacts|data/(?:raw|processed|private)|reports/private)(?:/|$)", re.IGNORECASE
    ),
    re.compile(r"(^|/)(?:id_rsa|id_ed25519|.*\.pem|.*\.key)$", re.IGNORECASE),
    re.compile(r"(^|/)(?:credentials\.json|secrets?\.ya?ml)$", re.IGNORECASE),
)


def _run(
    root: Path, args: list[str], *, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=root,
        input=input_text,
        text=True,
        errors="replace",
        capture_output=True,
        check=False,
        env={**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"},
    )


def _check(status: str, detail: str) -> dict[str, str]:
    return {"status": status, "detail": detail}


def _git_value(root: Path, *args: str) -> str | None:
    result = _run(root, ["git", *args])
    return result.stdout.strip() if result.returncode == 0 else None


def _identity(root: Path, kind: str) -> dict[str, str]:
    raw = _git_value(root, "var", f"GIT_{kind}_IDENT")
    if raw is None:
        return _check("FAIL", f"git var GIT_{kind}_IDENT failed")
    match = re.fullmatch(r"(.+) <([^<>]+)> \d+ [+-]\d{4}", raw)
    if not match:
        return _check("FAIL", f"GIT_{kind}_IDENT has an invalid format")
    name, email = match.groups()
    if (name, email) != (EXPECTED_NAME, EXPECTED_EMAIL):
        return _check("FAIL", f"expected {EXPECTED_NAME} <{EXPECTED_EMAIL}>")
    return _check("PASS", "identity matches required author")


def _changed_paths(root: Path) -> set[str]:
    staged = _run(root, ["git", "diff", "--cached", "--name-only", "-z"])
    unstaged = _run(root, ["git", "diff", "--name-only", "-z"])
    untracked = _run(root, ["git", "ls-files", "--others", "--exclude-standard", "-z"])
    paths: set[str] = set()
    for result in (staged, unstaged, untracked):
        if result.returncode == 0:
            paths.update(path for path in result.stdout.split("\0") if path)
    return paths


def _index_content_for_path(root: Path, path: str) -> tuple[bytes | None, bool]:
    process: subprocess.Popen[bytes] | None = None
    try:
        process = subprocess.Popen(
            ["git", "show", f":{path}"],
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"},
        )
        if process.stdout is None:
            process.kill()
            process.wait()
            return None, False
        content = process.stdout.read(MAX_CONTENT_BYTES + 1)
        if len(content) > MAX_CONTENT_BYTES:
            process.kill()
            process.wait()
            return None, True
        return (content if process.wait() == 0 else None), False
    except OSError:
        return None, False
    finally:
        if process is not None:
            if process.poll() is None:
                process.kill()
                process.wait()
            if process.stdout is not None:
                process.stdout.close()


def _working_tree_content_for_path(root: Path, path: str) -> tuple[bytes | None, bool]:
    parts = path.split("/")
    if not parts or any(part in {"", ".", ".."} for part in parts):
        return None, False
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        return None, True

    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    file_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    root_fd: int | None = None
    directory_fd: int | None = None
    file_fd: int | None = None
    try:
        root_fd = os.open(root.resolve(), directory_flags)
        directory_fd = root_fd
        for part in parts[:-1]:
            next_fd = os.open(part, directory_flags, dir_fd=directory_fd)
            if directory_fd != root_fd:
                os.close(directory_fd)
            directory_fd = next_fd
        file_fd = os.open(parts[-1], file_flags, dir_fd=directory_fd)
        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            return None, False
        if metadata.st_size > MAX_CONTENT_BYTES:
            return None, True

        content = bytearray()
        while len(content) <= MAX_CONTENT_BYTES:
            chunk = os.read(file_fd, min(64 * 1024, MAX_CONTENT_BYTES + 1 - len(content)))
            if not chunk:
                break
            content.extend(chunk)
        if len(content) > MAX_CONTENT_BYTES:
            return None, True
        return bytes(content), False
    except OSError:
        # O_NOFOLLOW rejects both a symlink file and a symlink in any parent path.
        return None, False
    finally:
        if file_fd is not None:
            os.close(file_fd)
        if directory_fd is not None and directory_fd != root_fd:
            os.close(directory_fd)
        if root_fd is not None:
            os.close(root_fd)


def _content_for_path(root: Path, path: str) -> tuple[list[bytes], bool]:
    contents: list[bytes] = []
    scan_limit_exceeded = False
    indexed, index_limit_exceeded = _index_content_for_path(root, path)
    working_tree, working_limit_exceeded = _working_tree_content_for_path(root, path)
    if indexed is not None:
        contents.append(indexed)
    if working_tree is not None:
        contents.append(working_tree)
    scan_limit_exceeded = index_limit_exceeded or working_limit_exceeded
    return contents, scan_limit_exceeded


def _forbidden_findings(root: Path) -> list[str]:
    findings: list[str] = []
    for path in sorted(_changed_paths(root)):
        if path != ".env.example" and any(pattern.search(path) for pattern in FORBIDDEN_NAMES):
            findings.append(f"forbidden asset path: {path}")
            continue
        contents, scan_limit_exceeded = _content_for_path(root, path)
        if scan_limit_exceeded:
            findings.append(f"content exceeds scan size limit: {path}")
        if any(pattern.search(content) for content in contents for pattern in SECRET_PATTERNS):
            findings.append(f"possible secret in staged/working-tree file: {path}")
    return findings


def _github_checks(root: Path, sha: str, branch: str) -> dict[str, dict[str, str]]:
    if shutil.which("gh") is None:
        blocked = _check("BLOCKED", "GitHub CLI (gh) is not installed")
        return {
            key: blocked.copy()
            for key in ("github_login", "github_push_permission", "open_pr", "ci_exact_sha")
        }

    auth = _run(root, ["gh", "auth", "status", "--hostname", "github.com"])
    if auth.returncode != 0:
        blocked = _check("BLOCKED", "gh is not authenticated for github.com")
        return {
            key: blocked.copy()
            for key in ("github_login", "github_push_permission", "open_pr", "ci_exact_sha")
        }

    login_result = _run(root, ["gh", "api", "user", "--jq", ".login"])
    login = login_result.stdout.strip() if login_result.returncode == 0 else ""
    login_check = (
        _check("PASS", "authenticated as expected GitHub user")
        if login == "mamin8002"
        else _check("FAIL", "GitHub login does not match mamin8002 or could not be verified")
    )

    permission_result = _run(
        root,
        ["gh", "api", f"repos/{REPOSITORY}", "--jq", ".permissions.push"],
    )
    permission = permission_result.stdout.strip().lower()
    permission_check = (
        _check("PASS", "push permission confirmed")
        if permission_result.returncode == 0 and permission == "true"
        else _check("FAIL", "push permission is absent or could not be verified")
    )

    pr_result = _run(
        root,
        [
            "gh",
            "pr",
            "list",
            "--repo",
            REPOSITORY,
            "--state",
            "open",
            "--head",
            f"mamin8002:{branch}",
            "--limit",
            "100",
            "--json",
            "number,headRefOid,headRefName,baseRefName,url",
        ],
    )
    default_branch_result = _run(
        root,
        ["gh", "api", f"repos/{REPOSITORY}", "--jq", ".default_branch"],
    )
    default_branch = (
        default_branch_result.stdout.strip() if default_branch_result.returncode == 0 else ""
    )
    prs: list[dict[str, Any]] = []
    if pr_result.returncode == 0:
        try:
            parsed = json.loads(pr_result.stdout)
            if isinstance(parsed, list) and all(isinstance(pr, dict) for pr in parsed):
                prs = parsed
        except json.JSONDecodeError:
            pass
    matching = [pr for pr in prs if pr.get("headRefOid") == sha and pr.get("headRefName") == branch]
    if pr_result.returncode != 0:
        pr_check = _check("BLOCKED", "could not query open pull requests")
    elif len(prs) == 1 and len(matching) == 1:
        base_branch = matching[0].get("baseRefName")
        if not default_branch:
            pr_check = _check("BLOCKED", "could not verify the repository default branch")
        elif not isinstance(base_branch, str) or not base_branch:
            pr_check = _check("FAIL", "the exact-SHA PR has no valid base branch")
        elif base_branch == branch:
            pr_check = _check("FAIL", "the PR base branch equals the working head branch")
        elif base_branch != default_branch:
            pr_check = _check(
                "FAIL", f"the PR base branch must be the repository default ({default_branch})"
            )
        else:
            pr_check = _check(
                "PASS",
                f"one open PR matches HEAD SHA and targets default branch {default_branch} "
                f"({matching[0].get('url', 'URL unavailable')})",
            )
    elif len(prs) > 1:
        pr_check = _check("FAIL", "more than one open PR exists for the working branch")
    else:
        pr_check = _check("FAIL", "no single open PR has a head SHA equal to HEAD")

    check_runs_result = _run(
        root,
        ["gh", "api", f"repos/{REPOSITORY}/commits/{sha}/check-runs", "--jq", ".check_runs"],
    )
    if check_runs_result.returncode != 0:
        ci_check = _check("BLOCKED", "could not query check runs for exact HEAD SHA")
    else:
        try:
            runs = json.loads(check_runs_result.stdout)
        except json.JSONDecodeError:
            runs = None
        if not isinstance(runs, list) or not runs:
            ci_check = _check("BLOCKED", "no check runs are available for exact HEAD SHA")
        elif any(not isinstance(run, dict) for run in runs):
            ci_check = _check("FAIL", "GitHub returned malformed check-run data")
        elif any(run.get("status") != "completed" for run in runs):
            ci_check = _check("BLOCKED", "one or more CI check runs are still in progress")
        elif any(run.get("conclusion") != "success" for run in runs):
            ci_check = _check("FAIL", "one or more CI check runs did not conclude successfully")
        else:
            ci_check = _check("PASS", f"{len(runs)} check run(s) succeeded for exact HEAD SHA")
    return {
        "github_login": login_check,
        "github_push_permission": permission_check,
        "open_pr": pr_check,
        "ci_exact_sha": ci_check,
    }


def build_report(root: Path) -> dict[str, Any]:
    sha = _git_value(root, "rev-parse", "HEAD")
    sha = sha if sha and re.fullmatch(r"[0-9a-f]{40,64}", sha) else None
    branch = _git_value(root, "branch", "--show-current")
    detached = not bool(branch)
    checks: dict[str, dict[str, str]] = {
        "head_sha": (
            _check("PASS", sha)
            if sha
            else _check("FAIL", "HEAD commit SHA could not be determined")
        ),
        "author_identity": _identity(root, "AUTHOR"),
        "committer_identity": _identity(root, "COMMITTER"),
        "branch": _check("PASS", EXPECTED_BRANCH)
        if branch == EXPECTED_BRANCH
        else _check("FAIL", "branch mismatch or detached HEAD"),
        "not_detached": _check("FAIL", "HEAD is detached")
        if detached
        else _check("PASS", "HEAD is attached to a branch"),
    }
    upstream = _git_value(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    checks["upstream"] = (
        _check("PASS", "upstream is origin/" + EXPECTED_BRANCH)
        if upstream == f"origin/{EXPECTED_BRANCH}"
        else _check("FAIL", "upstream must be origin/" + EXPECTED_BRANCH)
    )
    if upstream is None:
        checks["upstream_divergence"] = _check("FAIL", "upstream divergence cannot be checked")
    else:
        divergence = _run(
            root, ["git", "rev-list", "--left-right", "--count", "HEAD...@{upstream}"]
        )
        counts = re.fullmatch(r"\s*(\d+)\s+(\d+)\s*", divergence.stdout)
        if divergence.returncode != 0 or counts is None:
            checks["upstream_divergence"] = _check(
                "FAIL", "local ahead/behind counts against upstream could not be determined"
            )
        else:
            ahead, behind = (int(value) for value in counts.groups())
            checks["upstream_divergence"] = (
                _check("PASS", "local branch has no ahead/behind divergence from upstream")
                if ahead == 0 and behind == 0
                else _check(
                    "FAIL", f"local branch diverges from upstream (ahead={ahead}, behind={behind})"
                )
            )
    remotes = {}
    for operation in ("fetch", "push"):
        option = "--push" if operation == "push" else ""
        value = _git_value(root, "remote", "get-url", *([option] if option else []), "origin")
        remotes[operation] = value
    checks["origin_fetch"] = (
        _check("PASS", "origin fetch URL matches")
        if remotes["fetch"] == EXPECTED_REMOTE
        else _check("FAIL", "origin fetch URL mismatch")
    )
    checks["origin_push"] = (
        _check("PASS", "origin push URL matches")
        if remotes["push"] == EXPECTED_REMOTE
        else _check("FAIL", "origin push URL mismatch")
    )
    status = _run(root, ["git", "status", "--porcelain=v1", "--untracked-files=all"])
    checks["clean_tree"] = (
        _check("PASS", "working tree, index and untracked files are clean")
        if status.returncode == 0 and not status.stdout
        else _check("FAIL", "working tree, index or untracked files are dirty")
    )
    findings = _forbidden_findings(root)
    checks["no_forbidden_assets_or_secrets"] = (
        _check("FAIL", "; ".join(findings))
        if findings
        else _check("PASS", "no forbidden changed asset paths or secret patterns found")
    )
    checks.update(_github_checks(root, sha or "", branch or ""))
    return {
        "schema": "creditshield-handoff-check-v1",
        "criterion_id": "SUP-012",
        "repository": REPOSITORY,
        "head_sha": sha,
        "branch_name": branch or None,
        "checks": checks,
        "result": "PASS" if all(item["status"] == "PASS" for item in checks.values()) else "FAIL",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo", type=Path, default=Path.cwd(), help="Git repository root (default: cwd)"
    )
    parser.add_argument("--output", type=Path, help="Optional JSON output path")
    args = parser.parse_args(argv)
    report = build_report(args.repo.resolve())
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
