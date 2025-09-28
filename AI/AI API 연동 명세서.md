# AI 추론 Server API 연동 명세서

본 문서는 **백엔드 → AI 서버** 연동(요청/응답)과 **AI 서버 → 백엔드** 콜백(위험도 업데이트) 규격을 정리한 문서입니다.  
운영에서 바로 참고할 수 있도록 **요청 예시(cURL)**, **오류 케이스**, **래치(위험상태 유지) 정책**까지 포함합니다.

---

## 1) 공통

- **AI 서버 베이스 URL**: `http://127.0.0.1:9000`
  
- **타임스탬프 포맷**: ISO-8601, UTC 권장(예: `2025-09-20T11:00:10Z`)
  
- **틱 간격**: 기본 `10초` (`tick_seconds`는 `/ai/schema`로 노출)
  
- **센서 키(11개; 항상 모두 포함해서 전송)**  
  `door_bedroom, door_bathroom, door_entrance, door_fridge, pir_bedroom, pir_livingroom, pir_bathroom, light_bedroom, light_livingroom, light_bathroom, tv`

- **센서 값 정규화 규칙**  
  다음 값은 `1(ON)`으로 처리: `true / "true" / "on" / "open" / 1 / "1"`  
  위 이외의 모든 값은 `0(OFF)`로 처리

- **시간 동기**: 허브/백엔드 ↔ AI 서버 간 시계 오차 ±5~10초 이내 권장

- **에러 공통 형식(예)**:
  ```json
  { "detail": "error message" }
  ```
  또는
  ```json
  { "error": "missing_sensors", "missing": ["tv"], "expected": ["door_bedroom", "...", "tv"] }
  ```

## 2) 외부 접근 (Nginx 프록시)

- **AI 서버는 EC2 내부 `http://127.0.0.1:9000` 에서 동작**합니다.
- **외부 접근을 위해서는 Nginx에서 `/ai/` prefix를 9000번 포트로 프록시**해야 합니다.

### Nginx 예시 블록

location ^~ /ai/ {
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;

    proxy_connect_timeout 5s;
    proxy_read_timeout 60s;

    proxy_pass http://127.0.0.1:9000;
}

### 검증 방법
```bash
curl -s https://j13a503.p.ssafy.io/ai/health
# → {"status":"ok"}
```

## 3) 스키마 조회

### GET `/ai/schema`

AI 서버가 **필수로 기대하는 센서 목록**과 **틱 간격**을 조회합니다.

#### 응답(200)
```json
{
  "sensor_keys": [
    "door_bedroom","door_bathroom","door_entrance","door_fridge",
    "pir_bedroom","pir_livingroom","pir_bathroom",
    "light_bedroom","light_livingroom","light_bathroom","tv"
  ],
  "tick_seconds": 10,
  "notes": "각 값은 0/1 정수(불리언)로 전송하세요."
}
```

## 4) 단일 틱 수신 + 자동 추론

### POST `/ai/tick`

**권장 고정 포맷(공식):**
```json
{
  "senior_id": 1,
  "timestamp": "2025-09-20T11:00:10Z",
  "data": {
    "door_bedroom": 0, "door_bathroom": 0, "door_entrance": 0, "door_fridge": 1,
    "pir_bedroom": 0, "pir_livingroom": 0, "pir_bathroom": 0,
    "light_bedroom": 0, "light_livingroom": 0, "light_bathroom": 0, "tv": 0
  }
}
```

> 참고: 서버는 역사적 호환을 위해 **플랫 포맷**(센서를 최상위로)도 수용하지만, **문서상 공식 스키마는 위 1가지만**으로 합의 권장.

#### 동작
- 틱 저장(최근 24시간 윈도우 유지) → **즉시 추론** 수행.
- 결과가 **‘위험’이고 래치가 OFF**인 경우에만 백엔드로 콜백(§6).
- 래치 ON 상태에서는 모든 보고(위험/주의/안전)가 억제(§5).

#### 성공 응답(200)
```json
{
  "ok": true,
  "added": 1,
  "removed_old": 0,
  "total": 3,
  "inference": {
    "risk": "위험|주의|안전",
    "reason": "룰/ML 근거 문자열",
    "ens_score": -3.9454,
    "latched": true,
    "backend": {
      "ok": false,
      "status": 404,
      "resp": "{\"detail\":\"Not Found\"}"
    }
  }
}
```

#### 오류 응답 예시
- (422) 센서 누락
  ```json
  {
    "error": "missing_sensors",
    "missing": ["tv", "light_bathroom"],
    "expected": ["door_bedroom", "...", "tv"]
  }
  ```
- (422) `senior_id` 누락/형식 오류
  ```json
  { "detail": { "error": "invalid_senior_id", "value": null } }
  ```

#### cURL 예시
```bash
curl -sX POST http://127.0.0.1:9000/ai/tick \
  -H "Content-Type: application/json" \
  -d '{
    "senior_id": 1,
    "timestamp": "2025-09-20T11:00:20Z",
    "data": {
      "door_bedroom":0,"door_bathroom":0,"door_entrance":0,"door_fridge":1,
      "pir_bedroom":0,"pir_livingroom":0,"pir_bathroom":0,
      "light_bedroom":0,"light_livingroom":0,"light_bathroom":0,"tv":0
    }
  }'
```

## 5) 배치 추론 (디버그/백필용)

### POST `/ai/infer`

여러 틱을 한 번에 넣어 **오프라인 추론**. 운영 플로우는 `/ai/tick` 사용 권장.

#### 요청
```json
{
  "senior_id": 1,
  "ticks": [
    { "timestamp": "2025-09-20T11:00:00Z", "data": { "<11 sensors>" } }
  ]
}
```

#### 응답(200)
```json
{
  "senior_id": 1,
  "risk": "안전",
  "reason": "ML ens=-2.2255",
  "ens_score": -2.2255107,
  "backend": { "ok": false, "status": 404, "resp": "{\"detail\":\"Not Found\"}" }
}
```

## 6) 위험 래치(Latch) 정책

### 개념
- **위험 최초 감지** 시: **래치 ON** + 백엔드에 위험 보고(§6)  
- **래치 ON 유지 중**: **모든 보고 억제** (위험/주의/안전 불문)  
- **백엔드에서 현장 조치 완료** 후 **래치 해제**를 호출하면, 이후 보고를 재개

### 조회: GET `/ai/risk-latch?senior_id=1`
```json
// 래치 없음
{ "locked": false, "exists": false }

// 래치 ON
{
  "locked": "1",
  "risk": "위험",
  "reason": "냉장고 문열림 30s >= 20s",
  "since": 1758361642,
  "last": 1758361702
}
```

### 해제: POST `/ai/risk-clear`
```json
{ "senior_id": 1, "by": "backend", "note": "resolved" }
```

**응답**
```json
{ "ok": true }
```

> 내부 구현상 래치 키는 Redis에 저장되며, TTL(기본 48h) 안에 자동 만료됩니다(운영 중 조정 가능).

## 7) (AI→백엔드) 위험도 업데이트 콜백

**AI 서버가 백엔드로 호출**하는 엔드포인트입니다.  
`report_to_backend=true`이고 **래치 정책상 전송 가능한 경우에만** 호출됩니다.

### PUT `/seniors/{senior_id}/risk-level`

#### 요청 바디 (합의된 최종 스키마)
```json
{
  "risk_level": "안전|주의|위험",
  "reason": "룰/ML 근거 문자열"
}
```

- `ens_score`는 **보내지 않습니다**.
- 예시 `reason`  
  - 룰 기반: `"냉장고 문열림 20s >= 20s"`, `"24시간 냉장고 무사용"`, `"심야 현관문 120s 열림 >= 120s"` …  
  - ML 기반: `"ML ens=-2.2255"`

#### 기대 응답
- **200 OK**: 저장/갱신 성공
```json
{ "status": "ok" }
```

- 4xx/5xx: 실패(재시도는 AI 서버에서 수행하지 않음)

## 8) 디버그/모니터링

### GET `/ai/ticks/recent?senior_id=1&seconds=600&preview=10&anchor=latest`
- 최근 `seconds`초 범위 틱 조회(디버그용)
- `anchor=latest`는 저장된 마지막 틱 시각 기준(기본은 서버 now)

**응답**
```json
{ "count": 4, "preview": [ { "timestamp": "...", "data": { } } ] }
```

### 헬스체크
- `GET /health` → `{ "status":"ok" }`
- `GET /health?deep=true` → Redis 연결 여부 등 추가 정보 포함

## 9) 하드룰 요약 (운영 기본값)

- **냉장고 24시간 무사용** → 위험  
  (실제 24h 분량이 **충분히 관측된 경우에만** 평가하여 오탐 방지)

- **냉장고 문열림 20초 연속 유지** → 위험  
  (틱 간격 10s 기준, 연속 2틱 이상 ON)

- **욕실 장기 무활동**  
  - 20분: 주의  
  - 30분: 위험  
  (light_bathroom=1 & pir_bathroom=1 & door_bathroom=1 조합 기준)

- **심야(23~05) 현관문 장시간 열림**  
  - 1분: 주의  
  - 2분: 위험
  - 
- **현관문 반복 개방**  
  - 최근 20분 내 개방 상승(rising) 이벤트 3회 이상: 위험

> ML 추론은 최근 1시간(360틱) 윈도우로 수행하며, 모델/스케일러 메타에 맞춰 자동 featurize 됩니다.

## 10) 운영/보안 메모

- **인증**: 현재 AI 서버는 내부 네트워크/보안그룹으로 보호. 운영에선 Bearer 토큰 도입 가능(추후 협의).

- **타임아웃**: 백엔드 콜백 PUT은 5초 타임아웃. 실패 시 AI는 재시도하지 않습니다(래치가 전송 폭주를 억제).

- **성능 가정**: 10초마다 1틱/인당. 병렬 다수도 처리 가능(FastAPI).

- **장애 시**: 백엔드 콜백 실패하더라도 AI의 추론/래치 동작은 계속됩니다.

## 11) 통합 시나리오 예시

### A) 정상 플로우
1. 백엔드가 10초마다 `/ai/tick` 호출(11개 센서+타임스탬프 포함).  
2. AI는 틱 저장 → 즉시 추론 → 결과가 **위험**이고 래치 OFF면 백엔드에 PUT 콜백.  
3. 백엔드는 DB 갱신/알림/로봇 출동 등 처리.

### B) 위험 감지 후 래치
1. AI가 위험 최초 감지 → **래치 ON** + 콜백 1회.  
2. 래치 ON 동안 들어오는 모든 틱에 대한 보고는 **억제**(위험/주의/안전 불문).  
3. 현장 조치가 끝나면 백엔드가 `/ai/risk-clear` 호출 → 이후 재전송 재개.

## 부록: cURL 모음

### 냉장고 20초 연속 열림(10초 간격 2~3틱)
```bash
# t=00 안전
curl -sX POST http://127.0.0.1:9000/ai/tick -H "Content-Type: application/json" -d \
'{"senior_id":1,"timestamp":"2025-09-20T11:00:00Z","data":{"door_bedroom":0,"door_bathroom":0,"door_entrance":0,"door_fridge":0,"pir_bedroom":0,"pir_livingroom":0,"pir_bathroom":0,"light_bedroom":0,"light_livingroom":0,"light_bathroom":0,"tv":0}}'

# t=10 냉장고 ON
curl -sX POST http://127.0.0.1:9000/ai/tick -H "Content-Type: application/json" -d \
'{"senior_id":1,"timestamp":"2025-09-20T11:00:10Z","data":{"door_bedroom":0,"door_bathroom":0,"door_entrance":0,"door_fridge":1,"pir_bedroom":0,"pir_livingroom":0,"pir_bathroom":0,"light_bedroom":0,"light_livingroom":0,"light_bathroom":0,"tv":0}}'

# t=20 냉장고 ON → 위험 + 래치 ON
curl -sX POST http://127.0.0.1:9000/ai/tick -H "Content-Type: application/json" -d \
'{"senior_id":1,"timestamp":"2025-09-20T11:00:20Z","data":{"door_bedroom":0,"door_bathroom":0,"door_entrance":0,"door_fridge":1,"pir_bedroom":0,"pir_livingroom":0,"pir_bathroom":0,"light_bedroom":0,"light_livingroom":0,"light_bathroom":0,"tv":0}}'
```

### 래치 조회/해제
```bash
# 조회
curl -s "http://127.0.0.1:9000/ai/risk-latch?senior_id=1"

# 해제
curl -sX POST http://127.0.0.1:9000/ai/risk-clear \
  -H "Content-Type: application/json" \
  -d '{"senior_id":1,"by":"backend","note":"resolved"}'
```
