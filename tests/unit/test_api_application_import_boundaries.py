"""AST guard for transport/application dependencies.

`api.main` is the composition root and may wire adapters. All route modules
must remain transport-only and all application modules framework-independent.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).parents[2] / "src" / "creditshield"


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def _forbidden(imports: set[str], *, include_http: bool = False) -> set[str]:
    forbidden = {
        name
        for name in imports
        if name == "sqlalchemy"
        or name.startswith("sqlalchemy.")
        or name == "creditshield.adapters"
        or name.startswith("creditshield.adapters.")
    }
    if include_http:
        forbidden.update(
            name for name in imports if name == "fastapi" or name.startswith("fastapi.")
        )
    return forbidden


def test_api_transport_modules_do_not_import_persistence_or_adapters() -> None:
    violations = {
        path.name: sorted(_forbidden(_imports(path)))
        for path in (ROOT / "api").glob("*.py")
        if path.name != "main.py"
    }
    assert not {name: values for name, values in violations.items() if values}


def test_application_layer_is_independent_of_http_orm_and_adapters() -> None:
    violations = {
        str(path.relative_to(ROOT)): sorted(_forbidden(_imports(path), include_http=True))
        for path in (ROOT / "application").rglob("*.py")
    }
    assert not {name: values for name, values in violations.items() if values}
