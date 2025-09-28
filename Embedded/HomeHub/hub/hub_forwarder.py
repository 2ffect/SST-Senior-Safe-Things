#!/usr/bin/env python3
import os, json, time, logging
from datetime import datetime
import requests
from paho.mqtt import client as mqtt

# ====== 환경설정 (ENV로 덮어쓰기 가능) ======
MQTT_HOST    = os.getenv("MQTT_HOST", "10.42.0.219")   # 브로커 IP
MQTT_PORT    = int(os.getenv("MQTT_PORT", "1883"))
SUB_TOPIC    = os.getenv("SUB_TOPIC", "home/503/#")

# ★ Nginx 프록시 사용: 포트 없이 HTTPS 엔드포인트
BACKEND_URL  = os.getenv("BACKEND_URL", "https://j13a503.p.ssafy.io/api/iot/logs")
API_KEY      = os.getenv("API_KEY", "20gxF6G1MgMwcZ0h6eGTuivXRwwu1KsqwsJh9N9JBS0")  # 반드시 교체/ENV 주입
TIMEOUT_S    = float(os.getenv("HTTP_TIMEOUT", "5"))
QOS          = int(os.getenv("MQTT_QOS", "1"))

# HTTPS 검증 (기본 True). 필요 시 ONLY 임시로 false
VERIFY_SSL   = os.getenv("VERIFY_SSL", "true").lower() not in ("0", "false", "no")

# ====== 로깅 ======
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger("hub_forwarder")

def iso_ts_seconds():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

ALLOWED_TYPES = {
    "door_bedroom", "door_bathroom",
    "door_entrance", "door_fridge",
    "pir_bedroom", "pir_livingroom", "pir_bathroom",
    "light_bedroom", "light_livingroom", "light_bathroom",
    "power_tv",
}

def normalize_payload(raw: str, topic: str):
    """
    - MQTT 페이로드를 파싱해 백엔드가 받는 형식으로 정규화
    - {"ts":..., "data": {...}} 형태도 처리
    - 허용되지 않은 sensor_type은 제거
    """
    try:
        data = json.loads(raw)
    except Exception:
        data = None

    # "data" 래퍼 풀기
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        data = data["data"]

    # 정규 케이스: sensor_data 배열
    if isinstance(data, dict) and isinstance(data.get("sensor_data"), list):
        out = {
            "api_key": API_KEY,   # ★ 하드코딩 제거 → ENV 사용
            "sensor_data": []
        }
        for e in data["sensor_data"]:
            if not isinstance(e, dict):
                continue
            st = e.get("sensor_type")
            if st not in ALLOWED_TYPES:
                continue
            out_item = {
                "sensor_type": st,
                "sensor_value": e.get("sensor_value"),
                "event_description": e.get("event_description"),
                "timestamp": e.get("timestamp") or iso_ts_seconds(),  # 없으면 현재시각
            }
            out["sensor_data"].append(out_item)
        return out if out["sensor_data"] else None

    # 그 외는 무시
    return None

# ====== MQTT 콜백 ======
def on_connect(client, userdata, flags, rc, properties=None):
    log.info(f"[MQTT] connected rc={rc} → SUB '{SUB_TOPIC}' (QoS {QOS})")
    client.subscribe(SUB_TOPIC, qos=QOS)

def on_message(client, userdata, msg):
    if msg.retain:
        # retained 메시지는 건너뛰기
        return
    payload = msg.payload.decode("utf-8", errors="ignore")
    log.info(f"[MQTT <-] {msg.topic} {payload}")

    body = normalize_payload(payload, msg.topic)
    if not body:
        log.info("[SKIP] not a valid/allowed sensor payload")
        return

    # 간단 백오프 재시도
    delay = 1
    for attempt in range(5):
        try:
            r = requests.post(BACKEND_URL, json=body, timeout=TIMEOUT_S, verify=VERIFY_SSL)
            log.info(f"[HTTP ->] {BACKEND_URL} {r.status_code} {r.text[:200]}")
            break
        except Exception as e:
            log.error(f"[HTTP !!] attempt {attempt+1}: {e}")
            if attempt == 4:
                break
            time.sleep(delay)
            delay = min(delay * 2, 30)  # 1,2,4,8,16

def main():
    while True:
        try:
            # paho-mqtt v2 API로 DeprecationWarning 제거
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                            client_id="pi-hub-forwarder", clean_session=True)
            c.will_set("home/503/hub/status", payload='{"status":"down"}', qos=1, retain=True)
            c.on_connect = on_connect
            c.on_message = on_message

            c.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            # 허브 온라인 표시
            c.publish("home/503/hub/status", payload='{"status":"up"}', qos=1, retain=True)
            c.loop_forever()
        except Exception as e:
            log.error(f"[MQTT !!] {e} — 3초 후 재시도")
            time.sleep(3)

if __name__ == "__main__":
    main()
