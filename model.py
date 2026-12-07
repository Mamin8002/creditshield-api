from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier, Pool

FEATURES = [
    "RevolvingUtilizationOfUnsecuredLines",
    "NumberOfTime30-59DaysPastDueNotWorse",
    "DebtRatio",
    "MonthlyIncome",
    "NumberOfOpenCreditLinesAndLoans",
    "NumberOfTimes90DaysLate",
    "NumberRealEstateLoansOrLines",
    "NumberOfTime60-89DaysPastDueNotWorse",
    "NumberOfDependents",
]

FEATURE_INFO = {
    "RevolvingUtilizationOfUnsecuredLines": ("Использование доступного возобновляемого кредитного лимита", "доля использованного лимита"),
    "NumberOfTime30-59DaysPastDueNotWorse": ("Просрочки на 30–59 дней", "случаев за период наблюдения"),
    "DebtRatio": ("Соотношение долговых платежей и дохода", "коэффициент из датасета"),
    "MonthlyIncome": ("Ежемесячный доход", "значение из анкеты; валюта в датасете не указана"),
    "NumberOfOpenCreditLinesAndLoans": ("Открытые кредитные линии и займы", "счётов"),
    "NumberOfTimes90DaysLate": ("Просрочки на 90 дней и более", "случаев за период наблюдения"),
    "NumberRealEstateLoansOrLines": ("Кредиты и линии, связанные с недвижимостью", "счетов"),
    "NumberOfTime60-89DaysPastDueNotWorse": ("Просрочки на 60–89 дней", "случаев за период наблюдения"),
    "NumberOfDependents": ("Количество иждивенцев", "человек"),
}


def clean_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Apply documented data-quality rules shared by training and inference."""
    result = frame.loc[:, FEATURES].copy()
    result = result.apply(pd.to_numeric, errors="coerce")
    for col in (
        "NumberOfTime30-59DaysPastDueNotWorse",
        "NumberOfTimes90DaysLate",
        "NumberOfTime60-89DaysPastDueNotWorse",
    ):
        result.loc[result[col].isin([96, 98]), col] = np.nan
    result = result.replace([np.inf, -np.inf], np.nan)
    return result


class RiskModel:
    def __init__(self, bundle_path: str | Path):
        path = Path(bundle_path)
        if not path.is_file():
            raise FileNotFoundError(f"Не найдена обученная ML-модель: {path}. Запустите python train.py один раз.")
        self.bundle: dict[str, Any] = joblib.load(path)
        bundle_features = self.bundle.get("feature_names")
        if bundle_features != FEATURES:
            raise ValueError(
                "Состав признаков модели не совпадает с текущей безопасной схемой. "
                "Переобучите модель командой python train.py."
            )
        self.model = self.bundle["model"]
        self.model_type = self.bundle["model_type"]
        self.lower_caps = self.bundle["lower_caps"]
        self.upper_caps = self.bundle["upper_caps"]
        self.calibrator = self.bundle["calibrator"]
        self.model_version = self.bundle["model_version"]

    def _frame(self, features: dict[str, Any]) -> pd.DataFrame:
        missing = [name for name in FEATURES if name not in features]
        if missing:
            raise ValueError(f"Не переданы обязательные признаки: {', '.join(missing)}")
        frame = clean_frame(pd.DataFrame([features], columns=FEATURES))
        for name in FEATURES:
            value = frame.at[0, name]
            if pd.notna(value):
                frame.at[0, name] = float(np.clip(value, self.lower_caps[name], self.upper_caps[name]))
        return frame

    def _raw_probability(self, frame: pd.DataFrame) -> float:
        return float(self.model.predict_proba(frame)[0, 1])

    def _calibrated_probability(self, raw_probability: float) -> float:
        clipped = float(np.clip(raw_probability, 1e-6, 1 - 1e-6))
        logit = np.log(clipped / (1 - clipped))
        a, b = self.calibrator
        z = float(a + b * logit)
        return float(1 / (1 + np.exp(-np.clip(z, -30, 30))))

    def _contributions(self, frame: pd.DataFrame) -> np.ndarray:
        if self.model_type == "CatBoostClassifier":
            pool = Pool(frame, feature_names=FEATURES)
            values = self.model.get_feature_importance(pool, type="ShapValues")[0, :-1]
            return np.asarray(values, dtype=float)
        if self.model_type == "LogisticRegressionPipeline":
            transformed = self.model[:-1].transform(frame)
            coef = self.model[-1].coef_[0]
            return np.asarray(transformed[0] * coef, dtype=float)
        try:
            import shap
            explainer = shap.TreeExplainer(self.model)
            raw = explainer.shap_values(frame)
            if isinstance(raw, list):
                raw = raw[-1]
            array = np.asarray(raw)
            if array.ndim == 3:
                array = array[0, :, -1]
            elif array.ndim == 2:
                array = array[0]
            return array.astype(float)
        except Exception as exc:
            raise RuntimeError(f"Не удалось рассчитать локальные вклады признаков: {exc}") from exc

    def predict(self, features: dict[str, Any], top_n: int = 10) -> dict[str, Any]:
        frame = self._frame(features)
        raw_probability = self._raw_probability(frame)
        probability = self._calibrated_probability(raw_probability)
        contributions = self._contributions(frame)
        total = float(np.abs(contributions).sum()) or 1.0
        ranked = np.argsort(np.abs(contributions))[::-1][:top_n]
        factors = []
        for idx in ranked:
            name = FEATURES[int(idx)]
            value = frame.iloc[0][name]
            title, unit = FEATURE_INFO[name]
            contribution = float(contributions[int(idx)])
            factors.append({
                "code": name,
                "title": title,
                "contribution": contribution,
                "direction": ("increases_risk" if contribution > 0 else
                              "decreases_risk" if contribution < 0 else "neutral"),
                "importance_pct": round(abs(contribution) / total * 100, 1),
                "value": None if pd.isna(value) else float(value),
                "unit": unit,
            })
        return {
            "probability": round(probability, 6),
            "raw_probability": round(raw_probability, 6),
            "model_version": self.model_version,
            "target_event": "SeriousDlqin2yrs=1",
            "target_definition": "Серьёзная просрочка платежа в течение следующих двух лет по определению датасета GiveMeSomeCredit.",
            "risk_factors": factors,
        }
