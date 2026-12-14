"""Verify the pinned ML toolchain without opening datasets or fitting models."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

EXPECTED = {
    "catboost": "1.2.10",
    "interpret": "0.7.8",
    "joblib": "1.6.0",
    "lightgbm": "4.7.0",
    "matplotlib": "3.11.2",
    "numpy": "2.5.5",
    "optuna": "5.1.0",
    "pandas": "3.1.2",
    "scikit-learn": "1.10.0",
    "scipy": "1.18.1",
    "shap": "0.54.1",
    "xgboost-cpu": "3.4.1",
    "xlrd": "2.0.2",
}


def main() -> int:
    errors: list[str] = []
    for package, expected_version in EXPECTED.items():
        try:
            actual_version = version(package)
        except PackageNotFoundError:
            errors.append(f"{package}: NOT_INSTALLED (expected {expected_version})")
            continue
        if actual_version != expected_version:
            errors.append(f"{package}: found {actual_version}, expected {expected_version}")
        else:
            print(f"{package}=={actual_version}")

    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 2

    try:
        from catboost import CatBoostClassifier
        from interpret.glassbox import ExplainableBoostingClassifier
        from lightgbm import LGBMClassifier
        from optuna.samplers import TPESampler
        from sklearn.linear_model import LogisticRegression
        from xgboost import XGBClassifier
    except Exception as exc:  # noqa: BLE001 - report the exact import boundary failure.
        print(f"ERROR: ML import smoke failed: {type(exc).__name__}: {exc}")
        return 3

    classes = (
        CatBoostClassifier,
        ExplainableBoostingClassifier,
        LGBMClassifier,
        TPESampler,
        LogisticRegression,
        XGBClassifier,
    )
    print(f"ML import smoke passed ({len(classes)} public classes).")
    print("No dataset files were opened and no model was fitted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
