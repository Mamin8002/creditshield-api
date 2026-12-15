from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd
import pytest
from model import FEATURES, clean_frame
from schemas import CustomerFeatures, ChatRequest


def test_feature_count_and_cleaning_rules():
    assert len(FEATURES) == 10
    row = {name: 0.0 for name in FEATURES}
    row["age"] = 0
    row["NumberOfTimes90DaysLate"] = 98
    frame = clean_frame(pd.DataFrame([row]))
    assert pd.isna(frame.loc[0, "age"])
    assert pd.isna(frame.loc[0, "NumberOfTimes90DaysLate"])


def test_chat_rejects_unknown_feature():
    with pytest.raises(Exception):
        ChatRequest(dialog_id="1234567890123456", message="scenario", feature_changes={"unknown": 1})


def test_customer_features_require_all_ten_fields():
    with pytest.raises(Exception):
        CustomerFeatures(age=40)
