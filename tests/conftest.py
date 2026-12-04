"""测试夹具：真实 PostgreSQL 16 + 真实 Redis，schema 由 Alembic 迁移创建。"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import redis
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATABASE_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
REDIS_URL = os.environ.get("TEST_REDIS_URL") or os.environ.get("REDIS_URL")
if not DATABASE_URL or not REDIS_URL:
    pytest.exit(
        "需要 TEST_DATABASE_URL（PostgreSQL 16 测试库）与 TEST_REDIS_URL（Redis db5）环境变量",
        returncode=2,
    )

os.environ["DATABASE_URL"] = DATABASE_URL
os.environ["REDIS_URL"] = REDIS_URL
os.environ.setdefault("RATE_LIMIT_PREFIX", "ch2265:test")

from app.main import app  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from tools.evidence import reset_measured  # noqa: E402

RATE_LIMIT_PREFIX = os.environ["RATE_LIMIT_PREFIX"]
engine = create_engine(DATABASE_URL, future=True, pool_size=5, max_overflow=10)


def _reset_schema() -> None:
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS member_post_likes"))
        conn.execute(text("DROP TABLE IF EXISTS member_posts"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))


def _upgrade() -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "head")


def _flush_redis() -> None:
    client = redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=5)
    keys = [key for key in client.scan_iter(match=f"{RATE_LIMIT_PREFIX}:*")]
    if keys:
        client.delete(*keys)


@pytest.fixture(scope="session", autouse=True)
def prepared_database():
    _reset_schema()
    _upgrade()
    _flush_redis()
    reset_measured()
    yield


@pytest.fixture()
def db():
    return engine


@pytest.fixture()
def make_post(db):
    def _make(status: str = "published", like_count: int = 0, site_id: str | None = None, title: str = "probe post") -> SimpleNamespace:
        site = site_id or f"site-{uuid.uuid4().hex[:10]}"
        with db.begin() as conn:
            row = conn.execute(
                text(
                    "INSERT INTO member_posts (org_id, site_id, author_id, title, status, like_count) "
                    "VALUES (:org, :site, :author, :title, :status, :count) RETURNING id"
                ),
                {
                    "org": "org-demo",
                    "site": site,
                    "author": "member-author",
                    "title": title,
                    "status": status,
                    "count": like_count,
                },
            ).scalar_one()
        return SimpleNamespace(id=row, site_id=site, title=title)

    return _make


@pytest.fixture()
def make_like(db):
    def _make(post_id, member_id: str, site_id: str, deleted: bool = False) -> None:
        with db.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO member_post_likes (org_id, site_id, post_id, member_id, created_by, deleted_at) "
                    "VALUES ('org-demo', :site, :post, :member, :member, CASE WHEN :deleted THEN now() ELSE NULL END)"
                ),
                {"site": site_id, "post": post_id, "member": member_id, "deleted": deleted},
            )

    return _make


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def sql(db):
    return db


def new_member() -> str:
    return f"member-{uuid.uuid4().hex[:10]}"


def headers(member_id: str, site_id: str) -> dict[str, str]:
    return {"X-Member-Id": member_id, "X-Site-Id": site_id}


def get_count(db, post_id) -> int:
    with db.begin() as conn:
        return int(
            conn.execute(
                text("SELECT like_count FROM member_posts WHERE id = :id"), {"id": post_id}
            ).scalar_one()
        )


def like_rows(db, post_id) -> tuple[int, int]:
    """返回 (全部行数, 有效行数)。"""
    with db.begin() as conn:
        total = conn.execute(
            text("SELECT count(*) FROM member_post_likes WHERE post_id = :id"), {"id": post_id}
        ).scalar_one()
        active = conn.execute(
            text("SELECT count(*) FROM member_post_likes WHERE post_id = :id AND deleted_at IS NULL"),
            {"id": post_id},
        ).scalar_one()
    return int(total), int(active)


def get_created_at(db, post_id):
    with db.begin() as conn:
        return conn.execute(
            text("SELECT max(created_at) FROM member_post_likes WHERE post_id = :id"), {"id": post_id}
        ).scalar_one()


def run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
