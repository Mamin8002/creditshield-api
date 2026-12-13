import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMMON_FORBIDDEN_PREFIXES = (
    "fastapi",
    "starlette",
    "sqlalchemy",
    "psycopg",
)
FORBIDDEN_BY_PACKAGE = {
    "domain": (
        "creditshield.core",
        "creditshield.application",
        "creditshield.adapters",
        "creditshield.api",
        "creditshield.worker",
    ),
    "core": (
        "creditshield.application",
        "creditshield.adapters",
        "creditshield.api",
        "creditshield.worker",
    ),
    "application": (
        "creditshield.adapters",
        "creditshield.api",
        "creditshield.worker",
    ),
}


def test_layer_import_boundaries_are_preserved() -> None:
    violations: list[str] = []
    for package, forbidden in FORBIDDEN_BY_PACKAGE.items():
        for path in (ROOT / "src" / "creditshield" / package).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                imported: list[str] = []
                if isinstance(node, ast.Import):
                    imported.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.append(node.module)
                for module in imported:
                    prefixes = (*COMMON_FORBIDDEN_PREFIXES, *forbidden)
                    if any(
                        module == prefix or module.startswith(f"{prefix}.") for prefix in prefixes
                    ):
                        violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {module}")
    assert not violations, "Forbidden imports in pure packages:\n" + "\n".join(violations)
