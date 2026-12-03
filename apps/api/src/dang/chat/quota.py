from __future__ import annotations

import hashlib
from typing import Any
from uuid import uuid4

from redis.exceptions import RedisError

from dang.chat.auth import ChatQuotaExceededError, ChatQuotaUnavailableError


class RedisChatQuota:
    """Atomic Redis-backed sliding-window quota shared by all API workers."""

    _SCRIPT = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]
local redis_time = redis.call('TIME')
local now = tonumber(redis_time[1]) * 1000 + math.floor(tonumber(redis_time[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window_ms)
local count = redis.call('ZCARD', key)
if count >= limit then
    return 0
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window_ms)
return 1
"""

    def __init__(
        self,
        redis_client: Any,
        *,
        requests_per_minute: int = 20,
        window_seconds: int = 60,
    ) -> None:
        if requests_per_minute < 1:
            raise ValueError("requests_per_minute must be positive")
        if window_seconds < 1:
            raise ValueError("window_seconds must be positive")
        self._redis = redis_client
        self._limit = requests_per_minute
        self._window_ms = window_seconds * 1000

    async def check(self, user_id: str, organization_id: str) -> None:
        if not user_id or not organization_id:
            raise ChatQuotaUnavailableError("Chat quota identity is incomplete")
        digest = hashlib.sha256(
            f"{organization_id}\x1f{user_id}".encode("utf-8")
        ).hexdigest()
        key = f"dang:chat:quota:v1:{digest}"
        try:
            allowed = await self._redis.eval(
                self._SCRIPT,
                1,
                key,
                self._window_ms,
                self._limit,
                uuid4().hex,
            )
        except RedisError as exc:
            raise ChatQuotaUnavailableError("Chat quota service is unavailable") from exc
        except Exception as exc:
            raise ChatQuotaUnavailableError("Chat quota service is unavailable") from exc

        try:
            allowed = int(allowed)
        except (TypeError, ValueError) as exc:
            raise ChatQuotaUnavailableError("Chat quota service returned an invalid result") from exc
        if allowed != 1:
            raise ChatQuotaExceededError("Chat request quota exceeded")
