from __future__ import annotations
from typing import Dict, Any, List
from datetime import datetime
import json, time
from .redis_conn import get_redis

DAY_S = 24 * 3600

def _parse_ts_to_epoch(ts: str) -> int:
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    return int(datetime.fromisoformat(ts).timestamp())

def _ticks_key(senior_id: int) -> str:
    return f"ai:ticks:{senior_id}"

def append_tick(senior_id: int, tick: Dict[str, Any]) -> dict:
    r = get_redis()
    if not r:
        raise RuntimeError("Redis disabled")

    print(f"[DEBUG append_tick] Processing senior_id: {senior_id}")
    try:
        key = _ticks_key(senior_id)
        score = _parse_ts_to_epoch(tick["timestamp"])
        member = json.dumps(tick, separators=(",", ":"), ensure_ascii=False)

        print(f"    - Key: {key}")
        print(f"    - Score: {score}")
        print(f"    - Member: {member}")

        added = r.zadd(key, {member: score})
        print(f"    - zadd result (added): {added}")

        cutoff = int(time.time()) - DAY_S
        removed = r.zremrangebyscore(key, 0, cutoff)
        total = r.zcard(key)
        print(f"    - Removed: {removed}, Total after add/remove: {total}")

        return {"added": int(added), "removed_old": int(removed), "total": int(total)}
    except Exception as e:
        print(f"[ERROR in append_tick] An exception occurred: {e}")
        raise

def recent_ticks(senior_id: int, seconds: int, anchor: str = "now") -> List[Dict[str, Any]]:
    """
    anchor:
      - "now": 현재 서버 시각 기준
      - "latest": 저장된 마지막 틱 시각 기준
    """
    r = get_redis()
    if not r:
        return []
    key = _ticks_key(senior_id)

    if anchor == "latest":
        last = r.zrevrange(key, 0, 0, withscores=True)
        if not last:
            return []
        anchor_time = int(last[0][1])
    else:
        anchor_time = int(time.time())

    start = anchor_time - seconds
    rows = r.zrangebyscore(key, start, anchor_time)
    return [json.loads(x) for x in rows]
