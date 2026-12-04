"""AC1：同一会员对同一动态并发点赞 10 次，like_count 只 +1。"""
from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx

from app.db import SessionLocal
from app.main import app
from app.services import likes as likes_service
from tests.conftest import get_count, headers, like_rows, new_member
from tools.evidence import record


async def _fire_ten(post_id, request_headers, count: int):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testservice", timeout=60.0
    ) as client:
        calls = [
            client.put(f"/api/mini/posts/{post_id}/like", headers=request_headers)
            for _ in range(count)
        ]
        return await asyncio.gather(*calls)


async def _fire_ten_unlikes(post_id, request_headers, count: int):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testservice", timeout=60.0
    ) as client:
        calls = [
            client.delete(f"/api/mini/posts/{post_id}/like", headers=request_headers)
            for _ in range(count)
        ]
        return await asyncio.gather(*calls)


def test_ten_concurrent_http_likes_increment_once(client, make_post, db):
    post = make_post(like_count=0)
    member = new_member()
    responses = asyncio.run(_fire_ten(post.id, headers(member, post.site_id), 10))

    codes = [response.status_code for response in responses]
    assert codes == [200] * 10, codes
    counts = [response.json()["like_count"] for response in responses]
    assert counts == [1] * 10, counts
    assert all(response.json()["liked"] is True for response in responses)

    total, active = like_rows(db, post.id)
    assert get_count(db, post.id) == 1
    assert (total, active) == (1, 1)

    record("AC1", "并发 10 次 PUT 的返回码", "10x200", f"{codes.count(200)}x200")
    record("AC1", "并发 10 次 PUT 各自看到的 like_count", "均为 1", counts)
    record("AC1", "并发后数据库 like_count", 1, get_count(db, post.id))
    record("AC1", "并发后有效点赞记录数", 1, active)
    record("AC1", "并发后点赞记录总行数", 1, total)


def test_ten_db_connections_like_once(make_post, db):
    """10 个独立数据库连接 + 线程屏障，同时进入点赞写路径（多连接线程）。"""
    post = make_post(like_count=0)
    member = new_member()
    barrier = threading.Barrier(10)
    results: list[tuple[bool, int]] = [(False, -1)] * 10
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        session = SessionLocal()
        try:
            barrier.wait(timeout=30)
            results[index] = likes_service.like(
                session, post_id=post.id, member_id=member, site_id=post.site_id
            )
        except BaseException as exc:  # pragma: no cover - 仅用于断言失败信息
            errors.append(exc)
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(worker, range(10)))

    assert not errors, errors
    assert get_count(db, post.id) == 1
    assert like_rows(db, post.id) == (1, 1)
    assert {count for _, count in results} == {1}

    record("AC1", "10 连接并发后 like_count", 1, get_count(db, post.id))
    record("AC1", "10 连接并发后各连接返回值", "均为 (True, 1)", str(sorted(set(results))))


def test_concurrent_like_after_cancel_increments_once(client, make_post, db, make_like):
    """先有点赞再取消，随后并发 10 次点赞仍只 +1。"""
    post = make_post(like_count=0)
    member = new_member()
    make_like(post.id, member, post.site_id, deleted=True)
    responses = asyncio.run(_fire_ten(post.id, headers(member, post.site_id), 10))
    assert [response.status_code for response in responses] == [200] * 10
    assert get_count(db, post.id) == 1
    assert like_rows(db, post.id) == (1, 1)
    record("AC1", "软删记录上并发点赞后 like_count", 1, get_count(db, post.id))

def test_concurrent_unlikes_decrement_once(make_post, db, make_like):
    """预置 1 条有效点赞，10 个并发 DELETE：全部 200 liked=false，计数只减 1 次。

    unlike 是单条带谓词 UPDATE（deleted_at IS NULL）+ RETURNING：并发时只有
    真正把「有效」翻成「已删」的那条语句返回行，其余语句在 READ COMMITTED 下
    重新求值谓词时已看不到该行，因此不会重复减计数。
    """
    post = make_post(like_count=1)
    member = new_member()
    make_like(post.id, member, post.site_id)  # 1 条有效点赞
    responses = asyncio.run(_fire_ten_unlikes(post.id, headers(member, post.site_id), 10))

    codes = [response.status_code for response in responses]
    assert codes == [200] * 10, codes
    bodies = [response.json() for response in responses]
    assert all(body["liked"] is False for body in bodies), bodies
    assert all(body["like_count"] == 0 for body in bodies), bodies

    assert get_count(db, post.id) == 0
    assert like_rows(db, post.id) == (1, 0)

    record("AC1", "并发 10 次 DELETE 的返回码", "10x200", f"{codes.count(200)}x200")
    record("AC1", "并发 10 次 DELETE 后 like_count", 0, get_count(db, post.id))
    record("AC1", "并发 10 次 DELETE 后有效记录/总行", "0 / 1", "0 / 1")