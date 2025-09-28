# src/featurize.py
from __future__ import annotations
import numpy as np
import pandas as pd

def _add_time_features(df: pd.DataFrame, ts_col: str = "timestamp") -> pd.DataFrame:
    df = df.copy()
    df[ts_col] = pd.to_datetime(df[ts_col], utc=True).dt.tz_convert(None)
    df["hour"] = df[ts_col].dt.hour.astype("int16")
    df["minute"] = df[ts_col].dt.minute.astype("int16")
    df["weekday"] = df[ts_col].dt.weekday.astype("int16")
    df["is_weekend"] = (df["weekday"] >= 5).astype("int8")
    # 하루 주기(사인/코사인)
    seconds = (df[ts_col].view("int64") // 1_000_000_000) % (24 * 3600)
    df["sin_day"] = np.sin(2 * np.pi * seconds / (24 * 3600))
    df["cos_day"] = np.cos(2 * np.pi * seconds / (24 * 3600))
    return df

def build_X_for_ticks(df_ticks: pd.DataFrame, meta: dict, ts_col: str = "timestamp") -> np.ndarray:
    """
    meta["features"] (훈련 시 사용한 전체 피처 목록)과 동일한 컬럼/순서를 맞춰 X를 생성.
    meta["sensor_cols"]가 df에 없으면 0으로 채움.
    """
    df = df_ticks.copy()

    # 센서 컬럼이 빠져 있으면 0으로 만들어 둠
    for c in meta.get("sensor_cols", []):
        if c not in df.columns:
            df[c] = 0

    # 시간 파생변수(훈련 파이프라인의 일부를 경량 복제)
    df = _add_time_features(df, ts_col=ts_col)

    # 숫자형만 추출
    num = df.select_dtypes(include=[np.number]).replace([np.inf, -np.inf], np.nan).fillna(0.0)

    # 훈련 피처 전체(meta["features"])가 없으면 0으로 만들어 순서까지 동일하게 정렬
    feats = list(meta.get("features", []))
    for c in feats:
        if c not in num.columns:
            num[c] = 0.0

    X = num[feats].fillna(0.0).to_numpy()
    return X
