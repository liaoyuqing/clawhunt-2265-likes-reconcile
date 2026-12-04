"""运行配置：全部来自环境变量，缺少必填项时启动即失败，不在代码中保存任何连接串或口令。"""
from __future__ import annotations

import os
from dataclasses import dataclass


class ConfigError(RuntimeError):
    """必填环境变量缺失。"""


def _required(name: str) -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        raise ConfigError(f"environment variable {name} is required")
    return value.strip()


def _flag(name: str, default: str = "1") -> bool:
    return os.environ.get(name, default).strip().lower() not in {"0", "false", "no", "off"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    redis_url: str
    rate_limit_per_minute: int
    rate_limit_prefix: str
    rate_limit_fail_open: bool
    db_pool_size: int


def load_settings() -> Settings:
    return Settings(
        database_url=_required("DATABASE_URL"),
        redis_url=_required("REDIS_URL"),
        rate_limit_per_minute=int(os.environ.get("RATE_LIMIT_PER_MINUTE", "30")),
        rate_limit_prefix=os.environ.get("RATE_LIMIT_PREFIX", "ch2265:like").strip(),
        rate_limit_fail_open=_flag("RATE_LIMIT_FAIL_OPEN"),
        db_pool_size=int(os.environ.get("DB_POOL_SIZE", "15")),
    )


settings = load_settings()
