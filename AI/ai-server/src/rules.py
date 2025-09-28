from __future__ import annotations
from typing import List, Dict, Any
import pandas as pd

# --- 상수 정의 ---
BATHROOM_WARN_S   = 20 * 60   # 20분
BATHROOM_DANGER_S = 30 * 60   # 30분

FRONT_DOOR_NIGHT_START_H = 23
FRONT_DOOR_NIGHT_END_H   = 5
FRONT_DOOR_WARN_S   = 60      # 1분
FRONT_DOOR_DANGER_S = 120     # 2분
FRONT_DOOR_REPEAT_WINDOW_S = 20 * 60  # 20분
FRONT_DOOR_REPEAT_COUNT = 3

FRIDGE_NO_USE_S        = 24 * 3600  # 24시간
FRIDGE_OPEN_DANGER_S   = 20         # 20초

# --- 유틸 함수 ---
def _contiguous_on_durations(series: pd.Series, tick_seconds: int) -> list[int]:
    """연속 1 구간의 길이를 초 단위로 반환"""
    series = series.fillna(0).astype(int)
    durations, cnt = [], 0
    for v in series:
        if v == 1:
            cnt += 1
        else:
            if cnt > 0:
                durations.append(cnt * tick_seconds)
            cnt = 0
    if cnt > 0:
        durations.append(cnt * tick_seconds)
    return durations

def _is_night_hour(h: int) -> bool:
    return (h >= FRONT_DOOR_NIGHT_START_H) or (h < FRONT_DOOR_NIGHT_END_H)

def _as_int01(x) -> int:
    try:
        s = str(x).strip().lower()
        return 1 if (x is True or x == 1 or s == "1" or s in ("true", "on", "open")) else 0
    except Exception:
        return 0

# --- 메인 하드룰 ---
def evaluate_hard_rules(ticks: List[Dict[str, Any]], tick_seconds: int) -> Dict[str, Any]:
    """
    하드룰:
      1) 욕실 장기 무활동(불 ON + PIR 1 + door 1): 20분=주의 / 30분=위험
      2) 심야(23~05) 현관문 장시간 열림: 1분=주의 / 2분=위험
         + 20분 내 3회 이상 open 이벤트 → 위험
      3) 냉장고 문열림 20초 유지: 위험
      4) 냉장고 무사용: '관측 윈도우가 24h 이상'이고 그 사이에 한 번도 열리지 않으면 위험
    반환: {"hit": bool, "risk": "안전|주의|위험"|None, "reason": str|None}
    """
    if not ticks:
        return {"hit": False, "risk": None, "reason": None}

    # DataFrame 변환
    rows = []
    for t in ticks:
        r = {"timestamp": pd.to_datetime(t["timestamp"])}
        r.update(t.get("data", {}))
        rows.append(r)
    df = pd.DataFrame(rows).sort_values("timestamp").reset_index(drop=True)

    # -------- 1) 욕실 장기 무활동 --------
    for col in ("light_bathroom", "pir_bathroom", "door_bathroom"):
        if col not in df.columns:
            df[col] = 0
    bath_mask = (df["light_bathroom"].fillna(0).astype(int) == 1) & \
                (df["pir_bathroom"].fillna(0).astype(int) == 1) & \
                (df["door_bathroom"].fillna(0).astype(int) == 1)

    if bath_mask.any():
        durations, cnt = [], 0
        for v in bath_mask.astype(int):
            if v == 1:
                cnt += 1
            else:
                if cnt > 0:
                    durations.append(cnt * tick_seconds)
                cnt = 0
        if cnt > 0:
            durations.append(cnt * tick_seconds)
        max_d = max(durations) if durations else 0
        if max_d >= BATHROOM_DANGER_S:
            return {"hit": True, "risk": "위험", "reason": f"욕실 장기 무활동 {max_d}s >= {BATHROOM_DANGER_S}s"}
        if max_d >= BATHROOM_WARN_S:
            return {"hit": True, "risk": "주의", "reason": f"욕실 장기 무활동 {max_d}s >= {BATHROOM_WARN_S}s"}

    # -------- 2) 심야 현관문 열림 --------
    if "door_entrance" in df.columns:
        open_durations = _contiguous_on_durations(df["door_entrance"], tick_seconds)
        night_open = False
        if df["door_entrance"].fillna(0).astype(int).any():
            night_hours = df.loc[df["door_entrance"].fillna(0).astype(int) == 1, "timestamp"].dt.hour
            night_open = any(_is_night_hour(int(h)) for h in night_hours.unique())

        if night_open:
            for d in open_durations:
                if d >= FRONT_DOOR_DANGER_S:
                    return {"hit": True, "risk": "위험", "reason": f"심야 현관문 {d}s 열림 >= {FRONT_DOOR_DANGER_S}s"}
                if d >= FRONT_DOOR_WARN_S:
                    return {"hit": True, "risk": "주의", "reason": f"심야 현관문 {d}s 열림 >= {FRONT_DOOR_WARN_S}s"}

        rising = (df["door_entrance"].fillna(0).astype(int).diff() == 1)
        if not df.empty:
            end_ts = df["timestamp"].max()
            window_start = end_ts - pd.Timedelta(seconds=FRONT_DOOR_REPEAT_WINDOW_S)
            rising_in_window = rising & (df["timestamp"] >= window_start)
            if int(rising_in_window.sum()) >= FRONT_DOOR_REPEAT_COUNT:
                return {"hit": True, "risk": "위험", "reason": f"20분 내 현관 개방 {int(rising_in_window.sum())}회"}

    # -------- 3) 냉장고 문열림 20초 유지 --------
    if len(df) > 0:
        last_row = df.iloc[-1]
        if _as_int01(last_row.get("door_fridge", 0)) == 1:
            # 끝에서부터 연속 1 길이(초) 계산
            streak = 0
            for i in range(len(df) - 1, -1, -1):
                if _as_int01(df.iloc[i].get("door_fridge", 0)) == 1:
                    streak += tick_seconds
                else:
                    break
            if streak >= FRIDGE_OPEN_DANGER_S:
                return {"hit": True, "risk": "위험", "reason": f"냉장고 문열림 {streak}s >= {FRIDGE_OPEN_DANGER_S}s"}

    # -------- 4) 냉장고 무사용 24h (윈도우 커버리지 확인) --------
    any_use = any(_as_int01(t["data"].get("door_fridge", 0)) == 1 for t in ticks)
    if not any_use:
        first_ts = df["timestamp"].min()
        last_ts = df["timestamp"].max()
        window_span_s = (last_ts - first_ts).total_seconds()
        # 관측 구간이 24h '이상'일 때만 위험 인정 (slack으로 +tick_seconds)
        if window_span_s + tick_seconds >= FRIDGE_NO_USE_S:
            return {"hit": True, "risk": "위험", "reason": "24시간 냉장고 무사용"}

    # 미적중
    return {"hit": False, "risk": None, "reason": None}
