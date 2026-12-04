"""AC1 并发实测：HTTP 层 10 并发 + 数据库层 10 条独立连接，落证据 docs/checks/concurrency.log。"""
from __future__ import annotations

import asyncio
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import httpx
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import rate_limit  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services import likes as likes_service  # noqa: E402
from tools.evidence import record  # noqa: E402

LOG_PATH = ROOT / "docs" / "checks" / "concurrency.log"


def create_post(site: str, title: str) -> uuid.UUID:
    with engine.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO member_posts (org_id, site_id, author_id, title, status, like_count) "
                "VALUES ('org-demo', :site, 'member-author', :title, 'published', 0) RETURNING id"
            ),
            {"site": site, "title": title},
        ).scalar_one()


def post_state(post_id: uuid.UUID) -> tuple[int, int, int]:
    with engine.begin() as conn:
        count = conn.execute(
            text("SELECT like_count FROM member_posts WHERE id = :id"), {"id": post_id}
        ).scalar_one()
        total = conn.execute(
            text("SELECT count(*) FROM member_post_likes WHERE post_id = :id"), {"id": post_id}
        ).scalar_one()
        active = conn.execute(
            text("SELECT count(*) FROM member_post_likes WHERE post_id = :id AND deleted_at IS NULL"),
            {"id": post_id},
        ).scalar_one()
    return int(count), int(total), int(active)


async def http_ten(post_id: uuid.UUID, member: str, site: str) -> list[httpx.Response]:
    transport = httpx.ASGITransport(app=app)
    headers = {"X-Member-Id": member, "X-Site-Id": site}
    async with httpx.AsyncClient(
        transport=transport, base_url="http://probe-service", timeout=60.0
    ) as client:
        calls = [
            client.put(f"/api/mini/posts/{post_id}/like", headers=headers) for _ in range(10)
        ]
        return list(await asyncio.gather(*calls))


def main() -> int:
    lines: list[str] = []
    lines.append(f"# 并发点赞实测 {datetime.now().isoformat(timespec='seconds')}")
    lines.append("# 接口：PUT /api/mini/posts/{id}/like；数据库：PostgreSQL 16；缓存：Redis")

    site = f"probe-{uuid.uuid4().hex[:8]}"
    post_id = create_post(site, "并发探针：HTTP 层")
    member = f"member-{uuid.uuid4().hex[:10]}"
    responses = asyncio.run(http_ten(post_id, member, site))
    lines.append("## A. HTTP 层：同一会员 10 个并发请求（asyncio.gather，同步端点在线程池执行）")
    for index, response in enumerate(responses, start=1):
        body = response.json()
        lines.append(
            f"req={index:02d} status={response.status_code} liked={body.get('liked')} like_count={body.get('like_count')}"
        )
    http_count, http_total, http_active = post_state(post_id)
    lines.append(
        f"db like_count={http_count} total_rows={http_total} active_rows={http_active}"
    )
    http_ok = (
        [response.status_code for response in responses] == [200] * 10
        and all(response.json()["like_count"] == 1 for response in responses)
        and (http_count, http_total, http_active) == (1, 1, 1)
    )
    lines.append(f"A_RESULT={'PASS' if http_ok else 'FAIL'}")

    site_b = f"probe-{uuid.uuid4().hex[:8]}"
    post_b = create_post(site_b, "并发探针：数据库层")
    member_b = f"member-{uuid.uuid4().hex[:10]}"
    barrier = threading.Barrier(10)
    results: list[tuple[bool, int]] = [(False, -1)] * 10
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        session = SessionLocal()
        try:
            barrier.wait(timeout=30)
            results[index] = likes_service.like(
                session, post_id=post_b, member_id=member_b, site_id=site_b
            )
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(worker, range(10)))

    lines.append("## B. 数据库层：10 条独立连接 + 线程屏障同时进入点赞写路径")
    for index, (liked, count) in enumerate(results, start=1):
        lines.append(f"thread={index:02d} result=(liked={liked}, like_count={count})")
    db_count, db_total, db_active = post_state(post_b)
    lines.append(f"db like_count={db_count} total_rows={db_total} active_rows={db_active}")
    db_ok = (
        not errors
        and {count for _, count in results} == {1}
        and (db_count, db_total, db_active) == (1, 1, 1)
    )
    lines.append(f"B_RESULT={'PASS' if db_ok else 'FAIL'}")
    if errors:
        lines.append(f"errors={[type(exc).__name__ for exc in errors]}")

    # C. 取消点赞的原子性：1 条有效点赞，10 个并发 unlike 只减 1 次
    site_c = f"probe-{uuid.uuid4().hex[:8]}"
    post_c = create_post(site_c, "并发探针：取消点赞")
    member_c = f"member-{uuid.uuid4().hex[:10]}"
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE member_posts SET like_count = 1 WHERE id = :id"), {"id": post_c}
        )
        conn.execute(
            text(
                "INSERT INTO member_post_likes (org_id, site_id, post_id, member_id, created_by) "
                "VALUES ('org-demo', :site, :post, :member, :member)"
            ),
            {"site": site_c, "post": post_c, "member": member_c},
        )

    barrier_c = threading.Barrier(10)
    unlike_results: list[tuple[bool, int]] = [(True, -1)] * 10
    errors_c: list[BaseException] = []

    def unlike_worker(index: int) -> None:
        session = SessionLocal()
        try:
            barrier_c.wait(timeout=30)
            unlike_results[index] = likes_service.unlike(
                session, post_id=post_c, member_id=member_c, site_id=site_c
            )
        except BaseException as exc:  # pragma: no cover
            errors_c.append(exc)
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(unlike_worker, range(10)))

    lines.append("## C. 取消点赞：10 条独立连接 + 线程屏障同时 unlike（预置 1 条有效点赞）")
    for index, (liked, count) in enumerate(unlike_results, start=1):
        lines.append(f"thread={index:02d} result=(liked={liked}, like_count={count})")
    c_count, c_total, c_active = post_state(post_c)
    lines.append(f"db like_count={c_count} total_rows={c_total} active_rows={c_active}")
    c_ok = (
        not errors_c
        and all(liked is False for liked, _ in unlike_results)
        and {count for _, count in unlike_results} == {0}
        and (c_count, c_total, c_active) == (0, 1, 0)
    )
    lines.append(f"C_RESULT={'PASS' if c_ok else 'FAIL'}")

    # D. 频率限制：空窗口 40 并发 hit，单条 Lua EVAL 下恰好 30 放行
    member_d = f"member-{uuid.uuid4().hex[:10]}"
    key_d = f"{settings.rate_limit_prefix}:{member_d}"
    rate_limit.client().delete(key_d)
    barrier_d = threading.Barrier(40)
    decisions: list[rate_limit.Decision | None] = [None] * 40

    def hit_worker(index: int) -> None:
        barrier_d.wait(timeout=60)
        decisions[index] = rate_limit.hit(member_d)

    with ThreadPoolExecutor(max_workers=40) as pool:
        list(pool.map(hit_worker, range(40)))

    allowed_d = sum(1 for decision in decisions if decision is not None and decision.allowed)
    denied_d = 40 - allowed_d
    zcard_d = int(rate_limit.client().zcard(key_d))
    rate_limit.client().delete(key_d)
    lines.append("## D. 频率限制：空窗口 40 个并发 hit（同一会员，单条 Lua EVAL 原子计数）")
    lines.append(f"allowed={allowed_d} denied={denied_d} zcard={zcard_d} limit=30")
    d_ok = (allowed_d, denied_d, zcard_d) == (30, 10, 30)
    lines.append(f"D_RESULT={'PASS' if d_ok else 'FAIL'}")

    lines.append(f"RESULT: {'PASS' if http_ok and db_ok and c_ok and d_ok else 'FAIL'}")
    lines.append("CONCURRENCY_OK" if http_ok and db_ok and c_ok and d_ok else "CONCURRENCY_FAILED")

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))

    if http_ok:
        record("AC1", "HTTP 层 10 并发后 like_count / 有效记录", "1 / 1", f"{http_count} / {http_active}", "docs/checks/concurrency.log")
    if db_ok:
        record("AC1", "数据库层 10 连接并发后 like_count / 有效记录", "1 / 1", f"{db_count} / {db_active}", "docs/checks/concurrency.log")
    if c_ok:
        record("AC1", "并发 10 次 unlike 后 like_count / 有效记录", "0 / 0", f"{c_count} / {c_active}", "docs/checks/concurrency.log")
    if d_ok:
        record("限流", "空窗口 40 并发 hit 放行/拒绝数", "30 / 10", f"{allowed_d} / {denied_d}", "docs/checks/concurrency.log")
        record("限流", "40 并发 hit 后 ZCARD", 30, zcard_d, "docs/checks/concurrency.log")
    return 0 if http_ok and db_ok and c_ok and d_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())