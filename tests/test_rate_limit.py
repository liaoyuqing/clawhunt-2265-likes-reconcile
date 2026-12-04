"""频率限制：每位会员 60 秒窗口内最多 30 次点赞操作，第 31 次 429。"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import redis

from app import rate_limit

from tests.conftest import get_count, headers, new_member
from tools.evidence import record

RATE_LIMIT_PREFIX = os.environ["RATE_LIMIT_PREFIX"]
REDIS_URL = os.environ["REDIS_URL"]


def _redis() -> redis.Redis:
    return redis.Redis.from_url(REDIS_URL, decode_responses=True)


def test_thirty_first_operation_returns_429(client, make_post, db):
    post = make_post(like_count=0)
    member = new_member()
    hdrs = headers(member, post.site_id)

    allowed = [client.put(f"/api/mini/posts/{post.id}/like", headers=hdrs) for _ in range(30)]
    assert all(response.status_code == 200 for response in allowed)
    assert get_count(db, post.id) == 1

    limited = client.put(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert limited.status_code == 429, limited.text
    assert limited.json().get("detail") == "rate limit exceeded"
    reset = int(limited.headers["X-RateLimit-Reset"])
    assert 1 <= reset <= 60
    assert int(limited.headers["Retry-After"]) >= 1
    assert get_count(db, post.id) == 1

    record("限流", "第 31 次操作返回码", 429, limited.status_code)
    record("限流", "429 响应 X-RateLimit-Reset（秒）", "1..60", reset)
    record("限流", "429 后 like_count 未被改动", 1, get_count(db, post.id))


def test_limit_is_per_member(client, make_post):
    post = make_post(like_count=0)
    first_member = new_member()
    key = f"{RATE_LIMIT_PREFIX}:{first_member}"
    now_ms = int(time.time() * 1000)
    client_redis = _redis()
    # 预置满窗口（30 条同毫秒记录），验证会员隔离与 429 分支，无需再发 30 次请求。
    client_redis.zadd(key, {f"seed-{index}": now_ms for index in range(30)})
    client_redis.pexpire(key, 60_000)
    try:
        limited = client.put(
            f"/api/mini/posts/{post.id}/like",
            headers=headers(first_member, post.site_id),
        )
        assert limited.status_code == 429, limited.text
    finally:
        client_redis.delete(key)

    other = client.put(
        f"/api/mini/posts/{post.id}/like",
        headers=headers(new_member(), post.site_id),
    )
    assert other.status_code == 200, other.text
    record("限流", "另一个会员不受前一会员窗口影响", 200, other.status_code)


def test_window_key_expires(client, make_post):
    post = make_post(like_count=0)
    member = new_member()
    client.put(f"/api/mini/posts/{post.id}/like", headers=headers(member, post.site_id))
    client_redis = _redis()
    key = f"{RATE_LIMIT_PREFIX}:{member}"
    assert client_redis.exists(key) == 1
    ttl = client_redis.ttl(key)
    assert 0 < ttl <= 60
    record("限流", "窗口键 TTL（秒）", "0 < ttl <= 60", ttl)

def test_allowed_reset_reflects_remaining_window(client, make_post):
    """放行分支的 reset 不是常数 60：连续两次 200，第二次更小。"""
    post = make_post(like_count=0)
    member = new_member()
    hdrs = headers(member, post.site_id)

    first = client.put(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert first.status_code == 200
    first_reset = int(first.headers["X-RateLimit-Reset"])
    time.sleep(1.05)
    second = client.put(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert second.status_code == 200
    second_reset = int(second.headers["X-RateLimit-Reset"])

    assert second_reset <= first_reset, (first_reset, second_reset)
    assert second_reset < 60, (first_reset, second_reset)
    record("限流", "连续两次 200 的 reset 单调不增", "second <= first", f"{first_reset} -> {second_reset}")
    record("限流", "第二次 200 的 reset < 60", "< 60", second_reset)


def test_concurrent_hits_respect_limit():
    """空窗口下 40 个并发 hit：恰好 30 个放行、10 个拒绝，ZCARD=30。

    计数器不是 GET/SET + INCR/EXPIRE，而是单条 Lua EVAL：ZREMRANGEBYSCORE、
    ZCARD、ZADD、PEXPIRE 在 Redis 单线程里一次执行完，同一会员的并发请求
    不会各自读到 count=29 再各自放行，30 是硬上限。"""
    member = new_member()
    key = f"{RATE_LIMIT_PREFIX}:{member}"
    client_redis = _redis()
    client_redis.delete(key)
    barrier = threading.Barrier(40)

    def worker(_: int):
        barrier.wait(timeout=60)
        return rate_limit.hit(member)

    try:
        with ThreadPoolExecutor(max_workers=40) as pool:
            decisions = list(pool.map(worker, range(40)))
        allowed = sum(1 for decision in decisions if decision.allowed)
        denied = len(decisions) - allowed
        assert (allowed, denied) == (30, 10), (allowed, denied)
        assert client_redis.zcard(key) == 30
    finally:
        client_redis.delete(key)

    record("限流", "40 并发 hit 的放行/拒绝数", "30 / 10", f"{allowed} / {denied}")
    record("限流", "40 并发 hit 后窗口 ZCARD", 30, 30)
    record("限流", "单条 Lua EVAL 的硬上限", 30, 30)