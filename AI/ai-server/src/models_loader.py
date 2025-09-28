# src/models_loader.py
from pathlib import Path
import os, joblib, boto3
from .config import settings

SCALER_FN = "scaler.joblib"
IFOREST_FN = "isolation_forest.joblib"
OCSVM_FN = "oneclass_svm.joblib"
META_FN = "meta.joblib"

LOCAL_FILES = [SCALER_FN, IFOREST_FN, OCSVM_FN, META_FN]

def _download_from_s3_if_needed():
    if not settings.s3_model_prefix:
        return  # S3 사용 안 함

    # ex: s3://sst-model/models/1/20250919-114826/
    prefix = settings.s3_model_prefix
    if not prefix.startswith("s3://"):
        raise ValueError(f"잘못된 S3 prefix: {prefix}")

    _, bucket_and_key = prefix.split("s3://", 1)
    parts = bucket_and_key.split("/", 1)
    bucket = parts[0]
    base_prefix = parts[1] if len(parts) > 1 else ""

    s3 = boto3.client(
        "s3",
        region_name=settings.aws_region,
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
    )

    local_dir = Path(settings.model_local_dir)
    local_dir.mkdir(parents=True, exist_ok=True)

    for fname in LOCAL_FILES:
        local_path = local_dir / fname
        if local_path.exists():
            continue  # 이미 있음
        key = f"{base_prefix}{fname}"
        print(f"[S3] {bucket}/{key} -> {local_path}")
        s3.download_file(bucket, key, str(local_path))

def load_models():
    _download_from_s3_if_needed()
    base = Path(settings.model_local_dir)
    scaler = joblib.load(base / SCALER_FN)
    iforest = joblib.load(base / IFOREST_FN)
    ocsvm = joblib.load(base / OCSVM_FN)
    meta = joblib.load(base / META_FN)
    return {"scaler": scaler, "iforest": iforest, "ocsvm": ocsvm, "meta": meta}

MODELS = None

def ensure_models():
    global MODELS
    if MODELS is None:
        MODELS = load_models()
    return MODELS
