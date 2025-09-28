# src/inference.py
from __future__ import annotations
from typing import List, Dict, Any
import pandas as pd, numpy as np
import requests
from .models_loader import ensure_models
from .config import settings
from .rules import evaluate_hard_rules
from .featurize import build_X_for_ticks
from .risk_latch import get_status as latch_status, lock as latch_lock, touch as latch_touch

def _decision_safe(model, X: np.ndarray) -> np.ndarray:
    # 더 클수록 이상치로 가정 (-decision_function)
    if hasattr(model, "decision_function"):
        return -np.asarray(model.decision_function(X)).ravel()
    if hasattr(model, "score_samples"):
        return -np.asarray(model.score_samples(X)).ravel()
    p = np.asarray(model.predict(X)).ravel()
    return (p == -1).astype(np.float32)

def _map_to_risk(ens: float) -> str:
    if ens >= settings.ens_danger_threshold:
        return "위험"
    if ens >= settings.ens_warn_threshold:
        return "주의"
    return "안전"

def _auth_headers():
    h = {"Content-Type": "application/json"}
    # 현재 인증 미도입 상태
    if settings.back_end_token:
        h["Authorization"] = f"Bearer {settings.back_end_token}"
    return h

def _report_risk_to_backend(senior_id: int, risk: str, reason: str) -> dict:
    """
    백엔드 보고 스키마: { "risk_level": "...", "reason": "..." }
    """
    if not settings.report_to_backend:
        return {"ok": False, "skipped": True, "status": None, "resp": "report_to_backend=False"}
    url = settings.backend_url.rstrip("/") + f"/seniors/{senior_id}/risk-level"
    try:
        body = {"risk_level": risk, "reason": reason}
        r = requests.put(url, json=body, headers=_auth_headers(), timeout=5)
        return {"ok": r.status_code == 200, "status": r.status_code, "resp": r.text}
    except Exception as e:
        return {"ok": False, "status": None, "resp": str(e)}

def _report_error_to_backend(msg: str) -> dict:
    if not settings.report_to_backend:
        return {"ok": False, "skipped": True, "status": None, "resp": "report_to_backend=False"}
    url = settings.backend_url.rstrip("/") + "/ai/logs/errors"
    try:
        r = requests.post(url, json={"error_message": msg}, headers=_auth_headers(), timeout=5)
        return {"ok": r.status_code in (200, 201), "status": r.status_code, "resp": r.text}
    except Exception as e:
        return {"ok": False, "status": None, "resp": str(e)}

def run_inference(senior_id: int, ticks: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not ticks:
        return {
            "risk": "안전",
            "reason": "No data for inference",
            "ens_score": None,
            "latched": False,
            "backend": {"ok": False, "skipped": True, "status": None, "resp": "no_data"},
        }
    """
    파이프라인:
      1) 하드룰 평가 → 적중 시 위험/주의 결정(위험 우선)
      2) 미적중이면 ML 추론 → ens로 매핑
      3) 위험 래치 정책 적용:
         - 위험 감지 시: 래치 없으면 잠금+백엔드 보고, 이미 잠금이면 touch 후 백엔드 전송 스킵
         - 안전/주의 시: 래치 잠금이면 백엔드 전송 스킵, 아니면 백엔드 보고
      4) 예외 발생 시 /ai/logs/errors 보고(옵션)
    """
    try:
        # 래치 선조회(이미 잠겨있다면 이후 전송 정책에 반영)
        latch = latch_status(senior_id)
        latched = bool(latch.get("locked", False))

        # ens_score API 응답 노출용(백엔드 전송 X)
        ens_val: float | None = None

        # 1) 하드룰
        hr = evaluate_hard_rules(ticks, tick_seconds=settings.tick_seconds)
        if hr["hit"]:
            risk = hr["risk"] or "위험"
            reason = hr["reason"]

        else:
            # # =============== 시연 시 여기만 활성화 =========
            # # 하드룰 미적중 시 ML 비활성화 상태라면 고정값으로 처리
            # risk = "안전"
            # reason = hr.get("reason") or "정상"
            # ens_val = None
            # # ==========================================

            # 2) ML 추론
            models = ensure_models()
            meta = models["meta"]
            scaler = models["scaler"]
            iforest = models["iforest"]
            ocsvm = models["ocsvm"]

            df = pd.DataFrame([
                {"timestamp": t.get("timestamp"), **t.get("data", {})} for t in ticks
            ])
            df["timestamp"] = pd.to_datetime(df["timestamp"])
            df = df.sort_values("timestamp").reset_index(drop=True)

            # 훈련 피처와 동일한 모양으로 X 생성
            try:
                X = build_X_for_ticks(df, meta, ts_col="timestamp")
            except Exception as e:
                raise RuntimeError(f"[ML] feature build 실패: err={e}")

            try:
                Xs = scaler.transform(X)
            except Exception as e:
                raise RuntimeError(f"[ML] scaler 변환 실패: shape={X.shape}, err={e}")

            try:
                if_s = _decision_safe(iforest, Xs)
                oc_s = _decision_safe(ocsvm, Xs)
            except Exception as e:
                raise RuntimeError(f"[ML] 모델 추론 실패: {e}")

            if (not np.isfinite(if_s).all()) or (not np.isfinite(oc_s).all()):
                raise RuntimeError("[ML] score NaN/Inf detected")

            ens = float(((if_s + oc_s) / 2.0)[-1])
            ens_val = ens
            risk = _map_to_risk(ens)
            reason = f"ML ens={ens:.4f}"

        # 3) 래치 정책 적용 + 백엔드 보고 제어
        backend_result: Dict[str, Any]
        if risk == "위험":
            if not latched:
                # 최초 위험: 래치 잠금 + 보고
                latch_lock(senior_id, risk, reason)
                backend_result = _report_risk_to_backend(senior_id, risk, reason)
                latched = True
            else:
                # 이미 잠금: touch만 하고 보고 스킵
                latch_touch(senior_id, reason)
                backend_result = {"ok": False, "skipped": True, "status": None, "resp": "latched:true (danger suppressed)"}
        else:
            # 안전/주의
            if latched:
                backend_result = {"ok": False, "skipped": True, "status": None, "resp": "latched:true (non-danger suppressed)"}
            else:
                backend_result = _report_risk_to_backend(senior_id, risk, reason)

        return {"risk": risk, "reason": reason, "ens_score": ens_val, "latched": latched, "backend": backend_result}

    except Exception as e:
        _report_error_to_backend(f"inference_error: {e}")
        raise