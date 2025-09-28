# tests/test_rules_ml.sh
#!/usr/bin/env bash
set -euo pipefail

BASE="${BASE:-http://127.0.0.1:9000}"
SENIOR_ID="${SENIOR_ID:-1}"
TICK_SECONDS=10

# pretty print helper
jprint() { if command -v jq >/dev/null 2>&1; then jq .; else cat; fi; }

# epoch -> ISO-8601(Z)
to_iso() { date -u -d "@$1" "+%Y-%m-%dT%H:%M:%SZ"; }

# ticks 배열(JSON 문자열)을 /ai/infer로 보냄
infer_with_ticks() {
  local ticks_json="$1"
  curl -sS -X POST "$BASE/ai/infer" \
    -H "Content-Type: application/json" \
    -d "{\"senior_id\": $SENIOR_ID, \"ticks\": $ticks_json}" | jprint
}

# gen_tick_json <ISO8601> [k=v ...]
# 11개 센서를 기본 0으로 채우고, 인자로 온 k=v만 덮어씀
gen_tick_json() {
  local ts="$1"; shift || true
  python3 - "$ts" "$@" <<'PY'
import sys, json
ts = sys.argv[1]
pairs = sys.argv[2:]
keys = [
  "door_bedroom","door_bathroom","door_entrance","door_fridge",
  "pir_bedroom","pir_livingroom","pir_bathroom",
  "light_bedroom","light_livingroom","light_bathroom","tv"
]
d = {k: 0 for k in keys}
for kv in pairs:
    if "=" not in kv: 
        continue
    k, v = kv.split("=", 1)
    if k in d:
        try:
            d[k] = int(v)
        except:
            d[k] = 1 if str(v).lower() in ("true","on","open","1") else 0
print(json.dumps({"timestamp": ts, "data": d}, ensure_ascii=False))
PY
}

# 래치 초기화(없으면 ok:false 정상)
curl -sS -X POST "$BASE/ai/risk-clear" \
  -H "Content-Type: application/json" \
  -d "{\"senior_id\":$SENIOR_ID,\"by\":\"tests\",\"note\":\"reset\"}" >/dev/null || true

echo "== [RULE] 1) 냉장고 문열림 20s 유지 → '위험' =="
NOW=$(date -u +%s); BASE_E=$((NOW - (NOW % TICK_SECONDS)))
T1=$(to_iso $BASE_E)
T2=$(to_iso $((BASE_E + 10)))
ticks=$(printf '[%s,%s]' \
  "$(gen_tick_json "$T1" door_fridge=1)" \
  "$(gen_tick_json "$T2" door_fridge=1)")
infer_with_ticks "$ticks"; echo

echo "== [RULE] 2) 욕실 장기 무활동 30분 → '위험' =="
# light_bathroom=1 & pir_bathroom=1 & door_bathroom=1을 30분(= 1800s) 유지
BASE_E=$(( $(date -u +%s) - ($(date -u +%s) % TICK_SECONDS) - 1800 ))
arr=""
for i in $(seq 0 180); do   # 181틱 ≈ 1810s >= 1800s
  ts=$(to_iso $((BASE_E + i*TICK_SECONDS)))
  tick=$(gen_tick_json "$ts" light_bathroom=1 pir_bathroom=1 door_bathroom=1)
  if [ -z "$arr" ]; then arr="[$tick"; else arr="$arr,$tick"; fi
done
arr="$arr]"
infer_with_ticks "$arr"; echo

echo "== [RULE] 3) 심야(23~05) 현관 120s 열림 → '위험' =="
# 규칙은 '연속 1의 개수 * tick_seconds'로 계산 → 12틱 연속 ON 필요
BASE_NIGHT=$(date -u -d "2025-01-01 00:00:00Z" +%s)  # 00시(심야)
arr=""
for i in $(seq 0 11); do  # 12틱 * 10s = 120s
  ts=$(to_iso $((BASE_NIGHT + i*TICK_SECONDS)))
  tick=$(gen_tick_json "$ts" door_entrance=1)
  if [ -z "$arr" ]; then arr="[$tick"; else arr="$arr,$tick"; fi
done
arr="$arr]"
infer_with_ticks "$arr"; echo

echo "== [RULE] 4) 20분 내 현관 개방 3회 이상 → '위험' =="
# 0→1 상승 이벤트를 3회 만들기 (20분 윈도우 안)
BASE_E=$(( $(date -u +%s) - ($(date -u +%s) % TICK_SECONDS) - 600 )) # 지금-10분 기준
arr=""
vals=(0 1  0 1  0 1)  # 세 번의 상승 이벤트
for idx in "${!vals[@]}"; do
  ts=$(to_iso $((BASE_E + idx*TICK_SECONDS)))
  tick=$(gen_tick_json "$ts" door_entrance=${vals[$idx]})
  if [ -z "$arr" ]; then arr="[$tick"; else arr="$arr,$tick"; fi
done
arr="$arr]"
infer_with_ticks "$arr"; echo

echo "== [RULE] 5) 냉장고 24h 무사용 → '위험' =="
# 커버리지(끝-처음)가 24h 이상이고, 그 사이 단 한 번도 fridge=1이 없으면 '위험'
T0_E=$(( $(date -u +%s) - 86400 ))
T0=$(to_iso $T0_E)
T1=$(to_iso $((T0_E + 86400)))
ticks=$(printf '[%s,%s]' \
  "$(gen_tick_json "$T0" door_fridge=0)" \
  "$(gen_tick_json "$T1" door_fridge=0)")
infer_with_ticks "$ticks"; echo

echo "== [ML] 6) ML 스모크(안전 패턴) =="
# 모두 0으로 6틱(1분) 정도 → 음수 ENS(안전) 기대
BASE_E=$(( $(date -u +%s) - ($(date -u +%s) % TICK_SECONDS) ))
arr=""
for i in $(seq 0 5); do
  ts=$(to_iso $((BASE_E + i*TICK_SECONDS)))
  tick=$(gen_tick_json "$ts")
  if [ -z "$arr" ]; then arr="[$tick"; else arr="$arr,$tick"; fi
done
arr="$arr]"
infer_with_ticks "$arr"; echo

echo "== 완료 =="
