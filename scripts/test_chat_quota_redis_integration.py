from __future__ import annotations

import asyncio
import os

from redis.asyncio import Redis

from dang.chat.auth import ChatQuotaExceededError
from dang.chat.quota import RedisChatQuota


async def _allowed(quota: RedisChatQuota, user_id: str, organization_id: str) -> bool:
    try:
        await quota.check(user_id, organization_id)
    except ChatQuotaExceededError:
        return False
    return True


async def main() -> None:
    redis_url = os.environ.get("DANG_TEST_REDIS_URL", "").strip()
    if not redis_url:
        raise RuntimeError("DANG_TEST_REDIS_URL is required for Redis quota integration tests")

    redis = Redis.from_url(
        redis_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        await redis.flushdb()
        quota = RedisChatQuota(redis, requests_per_minute=3, window_seconds=60)

        concurrent_results = await asyncio.gather(
            *(_allowed(quota, "firebase-user-1", "org-alpha") for _ in range(12))
        )
        allowed = sum(concurrent_results)
        rejected = len(concurrent_results) - allowed
        if allowed != 3 or rejected != 9:
            raise AssertionError(
                f"Atomic quota mismatch: expected 3 allowed/9 rejected, got {allowed}/{rejected}"
            )

        await quota.check("firebase-user-2", "org-alpha")
        await quota.check("firebase-user-1", "org-beta")

        keys = await redis.keys("dang:chat:quota:v1:*")
        if len(keys) != 3:
            raise AssertionError(f"Expected three isolated quota keys, found {len(keys)}")
        for key in keys:
            if "firebase-user" in key or "org-alpha" in key or "org-beta" in key:
                raise AssertionError("Raw tenant/user identity leaked into Redis quota key")
            ttl = await redis.pttl(key)
            if not 0 < ttl <= 60_000:
                raise AssertionError(f"Unexpected quota key TTL: {ttl}")

        print(
            "Redis chat quota integration passed: atomic concurrent limit, "
            "tenant/user isolation, hashed keys and expiry verified."
        )
    finally:
        await redis.flushdb()
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
