from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd
import pytest
from model import FEATURES, clean_frame
from schemas import CustomerFeatures, ChatRequest


def test_feature_count_and_cleaning_rules():
    assert len(FEATURES) == 9
    assert "age" not in FEATURES
    row = {name: 0.0 for name in FEATURES}
    row["NumberOfTimes90DaysLate"] = 98
    frame = clean_frame(pd.DataFrame([row]))
    assert pd.isna(frame.loc[0, "NumberOfTimes90DaysLate"])
    assert "age" not in frame.columns


def test_chat_rejects_unknown_feature():
    with pytest.raises(Exception):
        ChatRequest(dialog_id="1234567890123456", message="scenario", feature_changes={"unknown": 1})


def test_customer_features_require_all_nine_predictors():
    with pytest.raises(Exception):
        CustomerFeatures(age=40)


def test_customer_features_reject_fractional_counters():
    row = {
        "RevolvingUtilizationOfUnsecuredLines": 0.4,
        "age": 40,
        "NumberOfTime30-59DaysPastDueNotWorse": 0.5,
        "DebtRatio": 0.2,
        "MonthlyIncome": 5000,
        "NumberOfOpenCreditLinesAndLoans": 4,
        "NumberOfTimes90DaysLate": 0,
        "NumberRealEstateLoansOrLines": 1,
        "NumberOfTime60-89DaysPastDueNotWorse": 0,
        "NumberOfDependents": 1,
    }
    with pytest.raises(ValueError, match="должен быть целым числом"):
        CustomerFeatures.model_validate(row)


def test_chat_rejects_fractional_count_changes():
    with pytest.raises(ValueError, match="Целочисленные признаки"):
        ChatRequest(
            dialog_id="1234567890123456",
            message="scenario",
            feature_changes={"NumberOfOpenCreditLinesAndLoans": 2.5},
        )


def test_chat_accepts_integer_count_changes():
    request = ChatRequest(
        dialog_id="1234567890123456",
        message="scenario",
        feature_changes={"NumberOfOpenCreditLinesAndLoans": 2},
    )
    assert request.feature_changes["NumberOfOpenCreditLinesAndLoans"] == 2


def test_age_is_legacy_optional_input_but_not_a_scenario_predictor():
    from schemas import CustomerFeatures
    from security_eval import FEATURES as SAMPLE_FEATURES

    features = {key: value for key, value in SAMPLE_FEATURES.items() if key != "age"}
    assert CustomerFeatures.model_validate(features)
    with pytest.raises(ValueError, match="Неизвестные признаки"):
        ChatRequest(
            dialog_id="1234567890123456",
            message="scenario",
            feature_changes={"age": 45},
        )
