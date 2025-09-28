# tests/test_ml_safe.sh
#!/usr/bin/env bash
set -euo pipefail

BASE="${BASE:-http://127.0.0.1:9000}"
SENIOR_ID="${SENIOR_ID:-1}"
TICK_SECONDS=10
# 0: 데모모드(ens_score 무시), 1: ML모드(ens_score 필수)
EXPECT_ML="${EXPECT_ML:-1}"   


# pretty print (jq 있으면 사용)
jprint() { if command -v jq >/dev/null 2>&1; then jq .; else cat; fi; }

# epoch -> ISO8601
to_iso() { date -u -d "@$1" "+%Y-%m-%dT%H:%M:%SZ" 2>/dev/null \
  || date -u -r "$1" "+%Y-%m-%dT%H:%M:%SZ" 2>/dev/null; }

# /ai/infer 호출
infer_with_ticks() {
  local ticks_json="$1"
  curl -sS -X POST "$BASE/ai/infer" \
    -H "Content-Type: application/json" \
    -d "{\"senior_id\": $SENIOR_ID, \"ticks\": $ticks_json}"
}

# 단일 tick 생성 (기본 0, 일부만 1)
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
    if "=" not in kv: continue
    k, v = kv.split("=", 1)
    if k in d:
        try: d[k] = int(v)
        except: d[k] = 1 if str(v).lower() in ("true","on","1") else 0
print(json.dumps({"timestamp": ts, "data": d}, ensure_ascii=False))
PY
}

# JSON 파싱: risk / ens_score / reason 을 탭으로 출력
pick_fields() {
  python3 - "$1" <<'PY'
import sys, json
raw = sys.argv[1]
try:
    data = json.loads(raw)
except Exception:
    print("\t\t")  # risk \t ens \t reason (전부 빈칸)
    sys.exit(0)

risk = data.get("risk", "?")
ens  = data.get("ens_score", None)
reason = data.get("reason", "")

if ens is None:
    ens_out = "null"
else:
    # 숫자 그대로 문자열화
    ens_out = str(ens)

print(f"{risk}\t{ens_out}\t{reason}")
PY
}

echo "== [ML-SAFE-ALL] 30틱 모두 ML 경로로 개별 검증 시작 =="

# 0) 시작 전에 래치 자동 해제
curl -sS -X POST "$BASE/ai/risk-clear" \
  -H "Content-Type: application/json" \
  -d "{\"senior_id\":$SENIOR_ID,\"by\":\"tests\",\"note\":\"reset\"}" >/dev/null || true

BASE_E=$(( $(date -u +%s) - ($(date -u +%s) % TICK_SECONDS) ))

for i in $(seq 0 29); do
  ts=$(to_iso $((BASE_E + i*TICK_SECONDS)))

  # 하드룰 회피: 냉장고/현관/욕실 관련 센서는 항상 0
  if (( i % 7 == 0 )); then
    TICK=$(gen_tick_json "$ts" pir_livingroom=1 tv=1)
  elif (( i % 11 == 0 )); then
    TICK=$(gen_tick_json "$ts" pir_bedroom=1 light_bedroom=1)
  else
    TICK=$(gen_tick_json "$ts")
  fi

  BODY=$(infer_with_ticks "[$TICK]")

  # 보기 좋게 출력
  echo "$BODY" | jprint

  # 단 한 번의 파이썬 호출로 세 필드 동시 파싱
  IFS=$'\t' read -r RISK ENS REASON < <(pick_fields "$BODY")

  echo "[tick $((i+1))/30 @ $ts] risk=$RISK ens=$ENS reason=$REASON"

  # 검증 분기
  if [ "$EXPECT_ML" = "1" ]; then
    # ML 모드: 안전 + ens_score 존재해야 함
    if [ "$RISK" != "안전" ] || [ -z "$ENS" ] || [ "$ENS" = "null" ]; then
      echo "✗ 실패(ML): $ts risk=$RISK ens=$ENS"; exit 1
    fi
  else
    # 데모 모드: 안전만 확인(ens_score는 null이어도 OK)
    if [ "$RISK" != "안전" ]; then
      echo "✗ 실패(데모): $ts risk=$RISK"; exit 1
    fi
  fi
done

echo "✓ 성공: 30틱 모두 ML 경로로 '안전' + ens_score 확인 완료"
