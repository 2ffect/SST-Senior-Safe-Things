# src/redis_conn.py
from __future__ import annotations
from dotenv import load_dotenv
import redis
from .config import settings
import os

# .env 파일 로드
load_dotenv()

_client: redis.Redis | None = None

def get_redis() -> redis.Redis | None:
    """환경설정에 따라 싱글톤 Redis 클라이언트 반환 (password/timeout 포함)."""
    global _client
    if not getattr(settings, "redis_enabled", False):
        return None
    if _client is None:
        _client = redis.Redis(
            host=os.getenv("REDIS_HOST"),
            port=os.getenv("REDIS_PORT"),
            password=os.getenv("REDIS_PASSWORD"),
        )
    return _client

def ping() -> bool:
    """실제 Redis PING 결과를 반환."""
    r = get_redis()
    if r is None:
        return False
    try:
        return bool(r.ping())
    except Exception:
        return False
