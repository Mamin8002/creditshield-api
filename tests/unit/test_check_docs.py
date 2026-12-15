import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import check_docs


def test_required_documentation_list_includes_normative_integration_and_security_docs() -> None:
    assert {
        "docs/integration.md",
        "docs/data-retention.md",
        "docs/threat-model.md",
        "docs/tenant-isolation.md",
    } <= set(check_docs.REQUIRED_FILES)


def test_required_file_check_fails_when_any_required_item_is_missing(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("present", encoding="utf-8")
    with pytest.raises(SystemExit, match="Required documentation missing") as error:
        check_docs.check_required_files(tmp_path)
    assert "docs/integration.md" in str(error.value)
