from __future__ import annotations

from dang.knowledge.scheduler import build_knowledge_scheduler


class KnowledgeWorkerFake:
    async def run_batch(self, *, limit: int = 10):
        raise AssertionError("The scheduler test must not execute the worker")


def test_knowledge_scheduler_is_disabled_without_explicit_opt_in() -> None:
    assert build_knowledge_scheduler(worker=None, enabled=False) is None


def test_knowledge_scheduler_requires_worker_when_enabled() -> None:
    import pytest

    with pytest.raises(RuntimeError, match="requires a configured knowledge worker"):
        build_knowledge_scheduler(worker=None, enabled=True)


def test_knowledge_scheduler_uses_explicit_validated_limits() -> None:
    scheduler = build_knowledge_scheduler(
        worker=KnowledgeWorkerFake(),
        enabled=True,
        interval_seconds=20,
        batch_size=12,
    )

    assert scheduler is not None
    job = scheduler.get_job("dang-knowledge-ingestion-poll")
    assert job is not None
    assert job.trigger.interval.total_seconds() == 20
    assert job.max_instances == 1


def test_knowledge_scheduler_rejects_out_of_range_limits() -> None:
    import pytest

    with pytest.raises(ValueError, match="interval"):
        build_knowledge_scheduler(
            worker=KnowledgeWorkerFake(),
            enabled=True,
            interval_seconds=0,
            batch_size=10,
        )

    with pytest.raises(ValueError, match="batch size"):
        build_knowledge_scheduler(
            worker=KnowledgeWorkerFake(),
            enabled=True,
            interval_seconds=5,
            batch_size=51,
        )
