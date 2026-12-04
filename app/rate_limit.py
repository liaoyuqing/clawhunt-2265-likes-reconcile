"""Redis 频率限制：每位会员 60 秒滑动窗口内最多 N 次点赞操作。

用 ZSET 记录每次操作的时间戳：进入时先清掉窗口外的成员，再判断计数。相比按整分钟分桶的固定窗口，
滑动窗口不会在分钟边界放行双倍请求，也不会出现窗口键未设过期导致的永久计数。
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass

import redis

from app.config import settings

log = logging.getLogger(__name__)

_client: redis.Redis | None = None

WINDOW_MS = 60_000

# KEYS[1]=窗口键 ARGV[1]=当前毫秒 ARGV[2]=窗口毫秒 ARGV[3]=上限 ARGV[4]=本次操作唯一标识
_SCRIPT = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local reset_ms = window
  if oldest[2] then
    reset_ms = tonumber(oldest[2]) + window - now
  end
  local reset = math.max(1, math.ceil(reset_ms / 1000))
  return {0, count, reset}
end
redis.call('ZADD', key, now, ARGV[4])
redis.call('PEXPIRE', key, window)
-- 放行路径同样算真实剩余：取窗口内最早一条，它滑出的时刻就是窗口重开的时刻。
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
local reset_ms = window
if oldest[2] then
  reset_ms = tonumber(oldest[2]) + window - now
end
return {1, count + 1, math.max(1, math.ceil(reset_ms / 1000))}
"""


def client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_timeout=2.0,
            socket_connect_timeout=2.0,
        )
    return _client


def ping() -> bool:
    return bool(client().ping())


@dataclass(frozen=True)
class Decision:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int
    degraded: bool = False


def hit(member_id: str) -> Decision:
    """计一次操作并返回是否放行。Redis 不可用时按配置降级。"""
    limit = settings.rate_limit_per_minute
    key = f"{settings.rate_limit_prefix}:{member_id}"
    try:
        script = client().register_script(_SCRIPT)
        allowed, count, reset_seconds = script(
            keys=[key],
            args=[int(time.time() * 1000), WINDOW_MS, limit, uuid.uuid4().hex],
        )
    except redis.RedisError as exc:
        log.warning("rate limiter unavailable: %s", type(exc).__name__)
        if settings.rate_limit_fail_open:
            return Decision(True, limit, limit, 60, degraded=True)
        return Decision(False, limit, 0, 60, degraded=True)
    allowed = bool(int(allowed))
    count = int(count)
    remaining = max(0, limit - count)
    return Decision(allowed, limit, remaining, max(1, int(reset_seconds)))
