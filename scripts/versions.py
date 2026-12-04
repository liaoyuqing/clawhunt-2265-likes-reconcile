"""打印运行环境与中间件版本（证据：docs/checks/versions.log）。"""
from __future__ import annotations

import platform
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import redis  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.config import settings  # noqa: E402

PACKAGES = [
    "fastapi",
    "uvicorn",
    "SQLAlchemy",
    "alembic",
    "psycopg",
    "redis",
    "pytest",
    "httpx",
]


def main() -> int:
    print(f"python {platform.python_version()} ({sys.executable})")
    print(f"platform {platform.system()} {platform.release()}")
    for name in PACKAGES:
        try:
            print(f"package {name} {metadata.version(name)}")
        except metadata.PackageNotFoundError:
            print(f"package {name} MISSING")

    engine = create_engine(settings.database_url)
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except Exception:
        pass
    with engine.connect() as conn:
        print("postgres " + str(conn.execute(text("SELECT version()")).scalar_one()).split(" on ")[0])
        vector = conn.execute(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        ).scalar()
        print("pgvector " + (str(vector) if vector else "not installed"))
        print("server_encoding " + str(conn.execute(text("SHOW server_encoding")).scalar_one()))
    engine.dispose()

    client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    info = client.info("server")
    print(f"redis {info.get('redis_version')} db{settings.redis_url.rsplit('/', 1)[-1]}")
    print(f"rate_limit per_minute={settings.rate_limit_per_minute} prefix={settings.rate_limit_prefix}")
    print("VERSIONS_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
