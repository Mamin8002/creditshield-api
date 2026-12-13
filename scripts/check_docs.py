"""Lightweight documentation and immutable acceptance-registry sanity checks."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_FILES = (
    "README.md",
    "SECURITY.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    ".env.example",
    "docs/architecture.md",
    "docs/configuration.md",
    "docs/api-contract.md",
    "docs/TECHNICAL_SPECIFICATION.md",
    "docs/production-readiness.md",
    "contracts/examples/decision-features.json",
    "contracts/examples/error-dependency-unavailable.json",
    "contracts/examples/explanation-queued.json",
    "contracts/examples/explanation-superseded.json",
    "contracts/examples/explanation-failed.json",
    "contracts/examples/explanation-completed-facts-only.json",
    "contracts/examples/explanation-limited-null-mode.json",
)
BASELINE_HASH = "8872fc7479e0f6d4dfb2e427fe792f207595fa759573027e02db9e1087ab8c6c"
SUPPLEMENTARY_IDS = {f"SUP-{i:03d}" for i in range(1, 13)}
EXPECTED_IDS = {
    *(f"A{i:02d}" for i in range(1, 11)),
    *(f"R{i:02d}" for i in range(1, 17)),
    *(f"V5-{i:02d}" for i in range(1, 13)),
    *(f"E2E-{i:02d}" for i in range(1, 12)),
    *(f"SCN-{i:02d}" for i in range(1, 17)),
}


def main() -> int:
    missing = [name for name in REQUIRED_FILES if not (ROOT / name).is_file()]
    if missing:
        raise SystemExit(f"Required documentation missing: {', '.join(missing)}")

    registry = (ROOT / "docs/production-readiness.md").read_text(encoding="utf-8")
    found = re.findall(
        r"^\|\s*((?:A\d{2})|(?:R\d{2})|(?:V5-\d{2})|(?:E2E-\d{2})|(?:SCN-\d{2}))\s*\|",
        registry,
        re.M,
    )
    if len(found) != 65 or set(found) != EXPECTED_IDS or len(found) != len(set(found)):
        raise SystemExit("The immutable 65-ID acceptance baseline is incomplete or duplicated")
    if BASELINE_HASH not in registry:
        raise SystemExit("The approved acceptance baseline manifest hash is missing")
    supplementary = re.findall(r"^\|\s*(SUP-\d{3})\s*\|", registry, re.M)
    if len(supplementary) != 12 or set(supplementary) != SUPPLEMENTARY_IDS:
        raise SystemExit("The 12 supplementary SUP IDs are incomplete or duplicated")

    broken: list[str] = []
    for markdown in ROOT.rglob("*.md"):
        if ".venv" in markdown.parts or ".git" in markdown.parts:
            continue
        content = markdown.read_text(encoding="utf-8")
        for target in re.findall(r"\[[^]]+\]\(([^)]+)\)", content):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            local_target = target.split("#", 1)[0]
            if local_target and not (markdown.parent / local_target).exists():
                broken.append(f"{markdown.relative_to(ROOT)} -> {target}")
    if broken:
        raise SystemExit("Broken local Markdown links:\n" + "\n".join(broken))

    print(
        f"Documentation OK; {len(EXPECTED_IDS)} baseline IDs and "
        f"{len(SUPPLEMENTARY_IDS)} supplementary IDs match the registry. "
        f"Approved manifest: {BASELINE_HASH}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
