# src/config.py
from pydantic import BaseSettings

class Settings(BaseSettings):
    backend_url: str = "http://localhost:8000"
    model_local_dir: str = "./models"
    ens_warn_threshold: float = 0.6
    ens_danger_threshold: float = 1.0
    tick_seconds: int = 10

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"

settings = Settings()
