# tests/test_latch.sh
#!/usr/bin/env bash
set -euo pipefail

BASE="${BASE:-http://127.0.0.1:9000}"
SENIOR_ID="${SENIOR_ID:-1}"

jprint() {
  if command -v jq >/dev/null 2>&1; then jq .; else cat; fi
}

iso_after() { # offset in seconds
  date -u -d "$1 seconds" "+%Y-%m-%dT%H:%M:%SZ"
}

post() { curl -sS "$@" ; echo; }

tick_all_zero() {
  local ts="$1"
  post -X POST "$BASE/ai/tick" -H "Content-Type: application/json" \
    -d @- <<JSON | jprint
{"senior_id":$SENIOR_ID,"timestamp":"$ts",
 "data":{"door_bedroom":0,"door_bathroom":0,"door_entrance":0,"door_fridge":0,
         "pir_bedroom":0,"pir_livingroom":0,"pir_bathroom":0,
         "light_bedroom":0,"light_livingroom":0,"light_bathroom":0,"tv":0}}
JSON
}

tick_fridge_open() {
  local ts="$1"
  post -X POST "$BASE/ai/tick" -H "Content-Type: application/json" \
    -d @- <<JSON | jprint
{"senior_id":$SENIOR_ID,"timestamp":"$ts",
 "data":{"door_bedroom":0,"door_bathroom":0,"door_entrance":0,"door_fridge":1,
         "pir_bedroom":0,"pir_livingroom":0,"pir_bathroom":0,
         "light_bedroom":0,"light_livingroom":0,"light_bathroom":0,"tv":0}}
JSON
}

echo "== 0) 스키마 확인 =="
post "$BASE/ai/schema" | jprint

echo "== 1) 현재 래치 상태 조회 =="
post "$BASE/ai/risk-latch?senior_id=$SENIOR_ID" | jprint || true

echo "== 2) 래치 해제 (백엔드 조치 완료 가정) =="
post -X POST "$BASE/ai/risk-clear" -H "Content-Type: application/json" \
  -d "{\"senior_id\":$SENIOR_ID,\"by\":\"script\",\"note\":\"reset before test\"}" | jprint

T0=$(iso_after +0)
T1=$(iso_after +10)
T2=$(iso_after +20)
T3=$(iso_after +30)

echo "== 3) 안전 틱 1건 전송 (래치 OFF 상태에서 정상 보고 시도) =="
tick_all_zero "$T0"

echo "== 4) 냉장고 20s 이상 열림 시나리오(10s 간격 3틱)으로 위험 유발 & 래치 ON =="
tick_fridge_open "$T1"
tick_fridge_open "$T2"
tick_fridge_open "$T3"

echo "== 5) 래치 상태 재확인 (locked=1 기대) =="
post "$BASE/ai/risk-latch?senior_id=$SENIOR_ID" | jprint

echo "== 6) 안전 틱 추가 전송 (래치 ON이므로 전송 억제되는지 확인) =="
tick_all_zero "$(iso_after +40)"

echo "== 7) 래치 해제 후 안전 틱 전송 → 전송 재개 확인 =="
post -X POST "$BASE/ai/risk-clear" -H "Content-Type: application/json" \
  -d "{\"senior_id\":$SENIOR_ID,\"by\":\"script\",\"note\":\"clear to resume\"}" | jprint
tick_all_zero "$(iso_after +50)"

echo "== 완료 =="
