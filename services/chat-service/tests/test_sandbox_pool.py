import pytest

from src.agents.sandbox_pool import WarmSandboxPool


class FakeExecutor:
    def __init__(self, port: int, cleaned: list[int]):
        self.port = port
        self.cleaned = cleaned

    def cleanup(self):
        self.cleaned.append(self.port)


def test_pool_warms_replacement_and_enforces_single_active_lease():
    built: list[int] = []
    cleaned: list[int] = []

    def factory(port: int):
        built.append(port)
        return FakeExecutor(port, cleaned)

    pool = WarmSandboxPool(factory, base_port=9100, idle_slots=1, max_active=1)
    assert pool.start(timeout_seconds=1)

    first = pool.acquire(timeout_seconds=1)
    assert first.executor.port == 9100
    with pytest.raises(TimeoutError):
        pool.acquire(timeout_seconds=0.02)

    first.executor.cleanup()
    pool.release(first)
    assert pool.start(timeout_seconds=1)

    second = pool.acquire(timeout_seconds=1)
    assert second.executor.port == 9101
    second.executor.cleanup()
    pool.release(second)
    assert pool.start(timeout_seconds=1)
    pool.close()

    assert len(built) >= 2
    assert len(cleaned) >= 3
