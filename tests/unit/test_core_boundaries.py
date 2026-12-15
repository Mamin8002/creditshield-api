import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PURE_FILES = (
    ROOT / "src/creditshield/core",
    ROOT / "src/creditshield/domain/explanations.py",
)
FORBIDDEN_IMPORTS = (
    "fastapi",
    "starlette",
    "sqlalchemy",
    "psycopg",
    "creditshield.adapters",
    "creditshield.application",
    "creditshield.api",
    "creditshield.worker",
    "transformers",
    "torch",
    "llama_cpp",
    "openai",
    "anthropic",
    "langchain",
)
FORBIDDEN_CLOCK_CALLS = {
    ("datetime", "now"),
    ("datetime", "utcnow"),
    ("date", "today"),
    ("time", "time"),
    ("time", "time_ns"),
}


def _python_files() -> list[Path]:
    paths: list[Path] = []
    for item in PURE_FILES:
        paths.extend(item.rglob("*.py") if item.is_dir() else [item])
    return paths


def test_core_and_explanation_domain_have_no_infrastructure_or_llm_imports() -> None:
    violations: list[str] = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported: list[str] = []
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
            for module in imported:
                if any(
                    module == prefix or module.startswith(f"{prefix}.")
                    for prefix in FORBIDDEN_IMPORTS
                ):
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {module}")
    assert not violations, "Forbidden Core imports:\n" + "\n".join(violations)


def test_core_does_not_read_system_clock_or_randomness() -> None:
    violations: list[str] = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported_modules: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_modules[alias.asname or alias.name.split(".")[0]] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    imported_modules[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        if any(name == "random" for name in imported_modules.values()):
            violations.append(f"{path.relative_to(ROOT)}: random module imported")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if not isinstance(node.func.value, ast.Name):
                continue
            module = imported_modules.get(node.func.value.id, node.func.value.id)
            if (module, node.func.attr) in FORBIDDEN_CLOCK_CALLS:
                violations.append(
                    f"{path.relative_to(ROOT)}:{node.lineno}: {module}.{node.func.attr}"
                )
    assert not violations, "Core must be deterministic and clock-free:\n" + "\n".join(violations)
