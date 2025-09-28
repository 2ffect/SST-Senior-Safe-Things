# src/risk_latch.py
"""
risk_level 위험으로 백엔드 보고 후
백엔드에서 '위험 해지' 수신 전 까지 다음 추론 결과 백엔드 전송 스킵 (추론은 진행)
'위험 해지' 후 직후 추론부터 다시 전송
"""
from __future__ import annotations
from typing import Optional, Dict, Any
import time, json
from .redis_conn import get_redis

# 래치 자동 만료(방어용). 필요 없다면 None 사용하거나 TTL_S를 매우 크게 설정
TTL_S = 48 * 3600

def _k(senior_id: int) -> str:
    return f"ai:latch:{senior_id}"

def _hist_k(senior_id: int) -> str:
    return f"ai:latch:hist:{senior_id}"

def _now() -> int:
    return int(time.time())

def get_status(senior_id: int) -> Dict[str, Any]:
    """현재 래치 상태 조회"""
    r = get_redis()
    if not r:
        return {"locked": False, "exists": False}
    data = r.hgetall(_k(senior_id))
    if not data:
        return {"locked": False, "exists": False}
    locked = str(data.get("locked", "0")) == "1"
    # 숫자 필드는 보기 좋게 int 변환
    for fld in ("since", "last"):
        if fld in data:
            try:
                data[fld] = int(data[fld])
            except Exception:
                pass
    return {"locked": locked, **data}

def lock(senior_id: int, risk: str, reason: str) -> bool:
    """위험 감지 → 래치 세트(처음 감지 시)"""
    r = get_redis()
    if not r:
        return False
    now = _now()
    pipe = r.pipeline()
    pipe.hset(_k(senior_id), mapping={
        "locked": "1",
        "risk": risk,
        "reason": reason,
        "since": str(now),
        "last": str(now),
    })
    if TTL_S:
        pipe.expire(_k(senior_id), TTL_S)
    pipe.execute()
    return True

def touch(senior_id: int, reason: Optional[str] = None) -> None:
    """래치 유지 중 최신 위험 감지가 또 들어오면 last/TTL 갱신"""
    r = get_redis()
    if not r:
        return
    now = _now()
    mapping = {"last": str(now)}
    if reason:
        mapping["reason"] = reason
    r.hset(_k(senior_id), mapping=mapping)
    if TTL_S:
        r.expire(_k(senior_id), TTL_S)

def clear_latch(senior_id: int, by: Optional[str] = None, note: Optional[str] = None) -> bool:
    """백엔드 ‘위험 해지’ 신호 수신 → 래치 해제(삭제), 간단한 히스토리 적재"""
    r = get_redis()
    if not r:
        return False
    key = _k(senior_id)
    prev = r.hgetall(key)
    hist = {
        "at": _now(),
        "by": by or "",
        "note": note or "",
        "prev": prev,
    }
    if prev:
        r.lpush(_hist_k(senior_id), json.dumps(hist, ensure_ascii=False, separators=(",", ":")))
    return bool(r.delete(key))
