from __future__ import annotations

import pytest
from redis.exceptions import RedisError

from dang.chat.auth import ChatQuotaExceededError, ChatQuotaUnavailableError
from dang.chat.quota import RedisChatQuota


class RedisEvalFake:
    def __init__(self, result=1, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.args = None

    async def eval(self, script, numkeys, key, window_ms, limit, member):
        self.args = (script, numkeys, key, window_ms, limit, member)
        if self.error is not None:
            raise self.error
        return self.result


@pytest.mark.asyncio
async def test_redis_chat_quota_uses_atomic_sliding_window_and_hashed_identity():
    redis = RedisEvalFake()
    quota = RedisChatQuota(redis, requests_per_minute=12, window_seconds=60)

    await quota.check("firebase-user-123", "org-alpha")

    script, numkeys, key, window_ms, limit, member = redis.args
    assert numkeys == 1
    assert key.startswith("dang:chat:quota:v1:")
    assert "firebase-user-123" not in key
    assert "org-alpha" not in key
    assert window_ms == 60_000
    assert limit == 12
    assert member
    assert "redis.call('TIME')" in script
    assert "ZREMRANGEBYSCORE" in script
    assert "ZADD" in script
    assert "PEXPIRE" in script


@pytest.mark.asyncio
async def test_redis_chat_quota_rejects_request_over_limit():
    redis = RedisEvalFake(result=0)
    quota = RedisChatQuota(redis, requests_per_minute=1)

    with pytest.raises(ChatQuotaExceededError, match="quota exceeded"):
        await quota.check("firebase-user-123", "org-alpha")


@pytest.mark.asyncio
async def test_redis_chat_quota_fails_closed_when_redis_is_unavailable():
    redis = RedisEvalFake(error=RedisError("connection refused"))
    quota = RedisChatQuota(redis)

    with pytest.raises(ChatQuotaUnavailableError, match="unavailable"):
        await quota.check("firebase-user-123", "org-alpha")


@pytest.mark.asyncio
async def test_redis_chat_quota_rejects_invalid_backend_result():
    redis = RedisEvalFake(result="not-an-integer")
    quota = RedisChatQuota(redis)

    with pytest.raises(ChatQuotaUnavailableError, match="invalid result"):
        await quota.check("firebase-user-123", "org-alpha")


@pytest.mark.asyncio
async def test_redis_chat_quota_rejects_missing_identity():
    redis = RedisEvalFake()
    quota = RedisChatQuota(redis)

    with pytest.raises(ChatQuotaUnavailableError, match="identity is incomplete"):
        await quota.check("", "org-alpha")


def test_redis_chat_quota_requires_positive_limits():
    redis = RedisEvalFake()
    with pytest.raises(ValueError, match="positive"):
        RedisChatQuota(redis, requests_per_minute=0)
    with pytest.raises(ValueError, match="positive"):
        RedisChatQuota(redis, window_seconds=0)
