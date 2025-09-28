# src/app.py
from __future__ import annotations

from fastapi import FastAPI, Query, HTTPException, Body
from pydantic import BaseModel
from typing import List, Dict, Any, Optional

# --- 내부 모듈 ---
# - run_inference: 하드룰 → 미적중 시 ML 추론 → 백엔드 보고까지 수행
# - ensure_models: 최초 기동 시 S3에서 모델 로드(로컬 캐시) + meta 제공
# - redis_conn: Redis 싱글톤 클라이언트(ping 포함)
# - redis_ring: 틱 링버퍼(시간 윈도우 저장/조회)
# - risk_latch: 위험 래치 현재 상태 조회 / 위험 해지 처리
from .inference import run_inference
from .models_loader import ensure_models
from .redis_conn import ping as redis_ping, get_redis
from .redis_ring import append_tick, recent_ticks
from .risk_latch import get_status as get_risk_latch_status, clear_latch as clear_risk_latch
from .config import settings

app = FastAPI(title="AI 실행 서버", version="0.3.0")

# 학습 시 사용된 '필수 센서 키' 목록 (모델 메타에서 로드)
EXPECTED_SENSORS: list[str] = []

# Pydantic 모델
class SensorTick(BaseModel):
    """
    단일 센서 틱 페이로드
      - timestamp: ISO8601 문자열 (예: "2025-09-20T11:00:10Z")
      - data: 센서 스냅샷. 반드시 EXPECTED_SENSORS 전부 포함해야 함
    """
    timestamp: str
    data: Dict[str, Any]

class InferenceRequest(BaseModel):
    """
    배치 추론 요청
      - senior_id: 대상 어르신 ID
      - ticks: 시간순 또는 무순서 가능 (서버에서 정렬)
    """
    senior_id: int
    ticks: List[SensorTick]

class RiskClearBody(BaseModel):
    """
    위험 래치 해제 요청 바디 (백엔드 조치 완료 시 호출)
      - senior_id: 대상 어르신 ID
      - by: 해제 주체(예: "backend")
      - note: 비고(Optional)
    """
    senior_id: int
    by: Optional[str] = None
    note: Optional[str] = None

# 유틸
def _normalize_sensor_payload(data: Dict[str, Any]) -> Dict[str, int]:
    """
    센서 값 정규화 & 필수키 검증
      - 필수키: EXPECTED_SENSORS (누락 시 422 응답)
      - 매핑 규칙(1): True, 1, "1", "true"/"on"/"open"(대소문자 무시)
      - 위 외 모든 값은 0 처리
      - extra key는 무시(필요시 400으로 막을 수 있음)
    """
    missing = [k for k in EXPECTED_SENSORS if k not in data]
    if missing:
        raise HTTPException(
            status_code=422,
            detail={"error": "missing_sensors", "missing": missing, "expected": EXPECTED_SENSORS},
        )
    norm: Dict[str, int] = {}
    for k in EXPECTED_SENSORS:
        v = data.get(k, 0)
        sval = str(v).strip()
        if v is True or v == 1 or sval == "1" or sval.lower() in ("true", "on", "open"):
            norm[k] = 1
        else:
            norm[k] = 0
    return norm

# /ai/tick 수신 시 자동 추론을 수행하기 위한 헬퍼
def _extract_senior_id(body: Dict[str, Any], senior_id_q: Optional[int]) -> int:
    """body 또는 쿼리스트링에서 senior_id 추출. 없으면 설정 또는 1로 폴백."""
    sid = body.get("senior_id", None)
    if sid is None:
        sid = senior_id_q
    if sid is None:
        sid = getattr(settings, "default_senior_id", 1)
    try:
        return int(sid)
    except Exception:
        raise HTTPException(status_code=422, detail={"error": "invalid_senior_id", "value": sid})

def _extract_timestamp(body: Dict[str, Any]) -> str:
    """
    timestamp 추출 규칙:
      - body.timestamp | body.ts | body.time
      - body.data.timestamp
    """
    ts = body.get("timestamp") or body.get("ts") or body.get("time")
    if not ts and isinstance(body.get("data"), dict):
        ts = body["data"].get("timestamp")
    if not ts:
        raise HTTPException(status_code=422, detail={"error": "missing_timestamp"})
    return str(ts)

def _extract_sensor_map(body: Dict[str, Any]) -> Dict[str, Any]:
    """
    센서 맵 추출 규칙:
      - body.data 가 dict면 그걸 우선 사용(단, 내부 timestamp 키는 제거)
      - 없으면 body 상위에서 known 키들을 제외하고 센서 키 후보를 수집
    """
    if isinstance(body.get("data"), dict):
        data = dict(body["data"])
        data.pop("timestamp", None)
        return data
    # flat payload 허용 (상위에 센서가 평평하게 있는 형태)
    known = {"senior_id", "timestamp", "ts", "time"}
    return {k: v for k, v in body.items() if k not in known}

# 앱 라이프사이클
@app.on_event("startup")
def on_startup():
    """
    서버 기동 시:
      1) 모델 메타 로드 후 EXPECTED_SENSORS 채움
      2) Redis 핑(로그용)
    """
    try:
        meta = ensure_models()["meta"]
        global EXPECTED_SENSORS
        EXPECTED_SENSORS = list(meta["sensor_cols"])
        print(f"[startup] EXPECTED_SENSORS = {EXPECTED_SENSORS}")
    except Exception as e:
        print(f"[startup] ensure_models failed: {e}")

    r = get_redis()
    if r:
        try:
            ok = r.ping()
            print(f"[redis] startup ping: {ok}")
        except Exception as e:
            print(f"[redis] startup ping failed: {e}")

# 헬스/스키마
@app.get("/ai/schema")
def ai_schema():
    """
    백엔드 통합용 스키마 조회:
      - sensor_keys: 반드시 포함해야 할 센서 키 목록
      - tick_seconds: 허브/백엔드가 전송하는 틱 간격
      - notes: 값 전송 규칙 메모
    """
    return {
        "sensor_keys": EXPECTED_SENSORS,
        "tick_seconds": settings.tick_seconds,
        "notes": "각 값은 0/1 정수(불리언)로 전송하세요.",
    }

@app.get("/health")
def health(deep: bool = Query(default=False)):
    """
    헬스 체크:
      - 기본: {"status":"ok"}
      - deep=true: Redis 연결상태 + 현재 기대 센서 목록 포함
    """
    if deep:
        return {
            "status": "ok",
            "redis": {"connected": redis_ping()},
            "expected_sensors": {"count": len(EXPECTED_SENSORS), "keys": EXPECTED_SENSORS},
        }
    return {"status": "ok"}

# 틱(링버퍼) API
@app.post("/ai/tick")
def push_single_tick(
    body: Dict[str, Any] = Body(...),
    senior_id: Optional[int] = Query(default=None, description="senior_id가 body에 없을 때 쿼리로 보낼 수 있음"),
):
    """
    단일 틱 저장(+자동 추론; B-2):
      - 유연 페이로드 허용
        A) { "senior_id", "timestamp", "data": { <11 sensors> } }
        B) { "senior_id", "data": { "timestamp": "...", <11 sensors> } }
        C) { "timestamp", <11 sensors flat...> }  # data 없이 상위 평평한 구조
      - senior_id 미전송 시: ?senior_id=... 또는 settings.default_senior_id(기본 1) 사용
      - timestamp 별칭: timestamp | ts | time | data.timestamp
      - 센서: data 내부 또는 상위(flat). 어떤 형태든 EXPECTED_SENSORS 전체가 있어야 하며, 없으면 422
      - 저장 후 최근 윈도우(24h)로 자동 추론 수행 → 응답에 inference 포함
    """
    # 1) 추출/정규화
    sid = _extract_senior_id(body, senior_id_q=senior_id)
    ts = _extract_timestamp(body)
    raw_sensors = _extract_sensor_map(body)
    norm = _normalize_sensor_payload(raw_sensors)

    # 2) 링버퍼 저장
    res = append_tick(sid, {"timestamp": ts, "data": norm})

    # 반환 형태 호환: dict 또는 (added, removed_old, total) 튜플 둘 다 지원
    if isinstance(res, dict):
        added = int(res.get("added", 0))
        removed_old = int(res.get("removed_old", 0))
        total = int(res.get("total", 0))
    else:
        added, removed_old, total = map(int, res)
 
    # 3) 자동 추론 - 하드룰(24h 필요) 커버를 위해 24h 윈도우 확보
    rule_sec = settings.rule_window_seconds
    ticks_for_infer = recent_ticks(sid, seconds=rule_sec, anchor="latest")
    inference = run_inference(sid, ticks_for_infer)

    return {
        "ok": True,
        "added": added,
        "removed_old": removed_old,
        "total": total,
        "inference": inference,
    }

@app.get("/ai/ticks/recent")
def get_recent_ticks(
    senior_id: int,
    seconds: int = 600,
    preview: int = 0,
    anchor: Optional[str] = None,
):
    """
    최근 틱 조회(디버그/모니터링용):
      - seconds: 현재(anchor 기준)부터 과거 몇 초 범위
      - preview: 앞부분 N개만 미리보기(0이면 전체)
      - anchor: "latest" 또는 ISO8601 타임스탬프
    """
    try:
        # recent_ticks가 (senior_id, seconds, preview, anchor)를 받는 구현인 경우
        items = recent_ticks(senior_id, seconds=seconds, preview=preview, anchor=anchor)
    except TypeError:
        # recent_ticks가 (senior_id, seconds, anchor="now")인 구현인 경우
        items = recent_ticks(senior_id, seconds, anchor or "now")
        if preview and preview > 0:
            items = items[:preview]

    return {"count": len(items), "preview": items}

# 위험 래치 API
@app.get("/ai/risk-latch")
def risk_latch_status(senior_id: int):
    """
    위험 래치 상태 조회:
      - locked: true/false
      - risk/reason/since/last 등
    """
    return get_risk_latch_status(senior_id)

@app.post("/ai/risk-clear")
def risk_clear(body: RiskClearBody):
    """
    위험 래치 해제:
      - 백엔드가 '위험 해지' 확정 시 호출
      - 이후부터는 정상적으로 결과 전송 재개
    """
    ok = clear_risk_latch(body.senior_id, by=body.by, note=body.note)
    return {"ok": bool(ok)}

# 추론 API
@app.post("/ai/infer")
def infer(req: InferenceRequest):
    """
    배치 추론:
      1) 각 tick.data를 정규화(필수키 검증 + 0/1 변환)
      2) run_inference 호출(하드룰 → 미적중 시 ML 추론 → 백엔드 보고)
      3) {"senior_id", "risk_level", "reason", "ens_score", "backend"} 반환
         - backend: 보고 시도 결과(통합 디버깅용)
    """
    ticks = []
    for t in req.ticks:
        norm = _normalize_sensor_payload(t.data)
        ticks.append({"timestamp": t.timestamp, "data": norm})
    result = run_inference(req.senior_id, ticks)
    return {"senior_id": req.senior_id, **result}
