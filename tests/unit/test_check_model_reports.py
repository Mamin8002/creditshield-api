import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import check_model_reports as checker

ROOT = Path(__file__).resolve().parents[2]


def _fixture_root(tmp_path: Path) -> Path:
    for relative in (
        checker.MODEL_CARD,
        checker.MODEL_COMPARISON,
        checker.PREREGISTRATION,
        checker.REGISTRY_SCHEMA,
    ):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    registry = tmp_path / checker.REGISTRY
    registry.parent.mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_reports_pass_structural_check_while_model_remains_untrained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_root(tmp_path)
    monkeypatch.setattr(checker, "verify_registry", lambda **_kwargs: (0, None))

    assert checker.validate_model_reports(root) == (0, None)


@pytest.mark.parametrize(
    "relative",
    [
        checker.MODEL_CARD,
        checker.MODEL_COMPARISON,
        checker.PREREGISTRATION,
        checker.REGISTRY_SCHEMA,
    ],
)
def test_missing_model_report_input_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: Path
) -> None:
    root = _fixture_root(tmp_path)
    (root / relative).unlink()
    monkeypatch.setattr(checker, "verify_registry", lambda **_kwargs: (0, None))

    with pytest.raises(ValueError, match="missing or unsafe"):
        checker.validate_model_reports(root)


@pytest.mark.parametrize("false_claim", ["MODEL_READY", "ACCEPTANCE PASS"])
def test_report_cannot_claim_model_ready_or_acceptance_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, false_claim: str
) -> None:
    root = _fixture_root(tmp_path)
    card_path = root / checker.MODEL_CARD
    card_path.write_text(
        card_path.read_text(encoding="utf-8") + f"\n{false_claim}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(checker, "verify_registry", lambda **_kwargs: (0, None))

    with pytest.raises(ValueError, match="model-ready or acceptance-success"):
        checker.validate_model_reports(root)


def test_preregistration_must_keep_training_unauthorized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_root(tmp_path)
    plan_path = root / checker.PREREGISTRATION
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    plan["approval"]["training_authorized"] = True
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    monkeypatch.setattr(checker, "verify_registry", lambda **_kwargs: (0, None))

    with pytest.raises(ValueError, match="training unauthorized"):
        checker.validate_model_reports(root)


def test_nonempty_experiment_registry_requires_report_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fixture_root(tmp_path)
    monkeypatch.setattr(checker, "verify_registry", lambda **_kwargs: (1, "a" * 64))

    with pytest.raises(ValueError, match="contains records"):
        checker.validate_model_reports(root)
