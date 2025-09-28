# src/config.py
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    # ---- 필수/주요 설정 ----
    backend_url: str = "https://j13a503.p.ssafy.io/api"
    model_local_dir: str = "./models"
    ens_warn_threshold: float = 0.6
    ens_danger_threshold: float = 1.0
    tick_seconds: int = 10
    back_end_token: str | None = None
    report_to_backend: bool = False

    # ---- 윈도우(초) ----
    # .env의 ML_WINDOW_SECONDS, RULE_WINDOW_SECONDS와 매핑됨
    ml_window_seconds: int = 86400
    rule_window_seconds: int = 86400
    # 기본 senior_id (body/쿼리에 없을 때 폴백)
    default_senior_id: int = 1

    # ---- Redis ----
    redis_enabled: bool = False
    redis_url: str = "redis://127.0.0.1:6379/1"
    redis_password: Optional[str] = None

    # ---- AWS/S3 ----
    aws_region: Optional[str] = None
    aws_access_key_id: Optional[str] = None
    aws_secret_access_key: Optional[str] = None
    s3_model_prefix: Optional[str] = None

    # pydantic v2 설정: .env 읽기 + extra 필드는 무시
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"  # 정의 안 된 키가 있어도 에러 내지 않음
    )

settings = Settings()
