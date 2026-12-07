"""A small warm pool of single-use Python sandbox executors."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SandboxLease:
    """An executor reserved for exactly one CodeAgent run."""

    slot: int
    executor: Any


class WarmSandboxPool:
    """Keep idle executors warm while destroying every executor after one run.

    `idle_slots=1, max_active=1` uses two host ports: one executor can be in use
    while a fresh replacement is prepared. The executor used for a task is never
    returned to the pool; its container is cleaned up by Smolagents.
    """

    def __init__(
        self,
        executor_factory: Callable[[int], Any],
        *,
        base_port: int = 8888,
        idle_slots: int = 1,
        max_active: int = 1,
    ) -> None:
        if idle_slots < 1 or max_active < 1:
            raise ValueError("Sandbox pool sizes must be positive.")
        self._factory = executor_factory
        self._idle_target = idle_slots
        self._max_active = max_active
        self._active_leases = 0
        self._ports = tuple(range(base_port, base_port + idle_slots + max_active))
        self._condition = threading.Condition()
        self._states = {slot: "empty" for slot in range(len(self._ports))}
        self._ready: list[SandboxLease] = []
        self._closed = False

    def _fill_locked(self) -> None:
        ready_or_building = sum(
            state in {"ready", "building"} for state in self._states.values()
        )
        while not self._closed and ready_or_building < self._idle_target:
            slot = next(
                (key for key, value in self._states.items() if value == "empty"),
                None,
            )
            if slot is None:
                return
            self._states[slot] = "building"
            thread = threading.Thread(
                target=self._build_slot,
                args=(slot,),
                name=f"smolagents-sandbox-warmup-{slot}",
                daemon=True,
            )
            thread.start()
            ready_or_building += 1

    def _build_slot(self, slot: int) -> None:
        executor = None
        try:
            executor = self._factory(self._ports[slot])
        except Exception:
            logger.exception("Failed to warm a Python sandbox executor (slot=%s).", slot)
        with self._condition:
            if self._closed:
                self._states[slot] = "empty"
                self._condition.notify_all()
                should_cleanup = executor is not None
            elif executor is None:
                self._states[slot] = "failed"
                self._condition.notify_all()
                should_cleanup = False
            else:
                self._states[slot] = "ready"
                self._ready.append(SandboxLease(slot=slot, executor=executor))
                logger.info("Python sandbox executor warmed (slot=%s).", slot)
                self._condition.notify_all()
                should_cleanup = False
        if should_cleanup and executor is not None:
            self._safe_cleanup(executor)

    @staticmethod
    def _safe_cleanup(executor: Any) -> None:
        try:
            executor.cleanup()
        except Exception:
            logger.warning("Failed to clean up an unused warm sandbox.", exc_info=True)

    def start(self, timeout_seconds: float = 45) -> bool:
        """Warm one idle executor; return False if startup warming times out/fails."""
        deadline = time.monotonic() + timeout_seconds
        with self._condition:
            self._fill_locked()
            while not self._closed:
                if len(self._ready) >= self._idle_target:
                    return True
                if not any(state == "building" for state in self._states.values()):
                    return False
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return False

    def acquire(self, timeout_seconds: float = 45) -> SandboxLease:
        """Lease a clean executor, creating one on demand if startup warmup failed."""
        deadline = time.monotonic() + timeout_seconds
        with self._condition:
            while not self._closed:
                if self._ready and self._active_leases < self._max_active:
                    lease = self._ready.pop(0)
                    self._states[lease.slot] = "leased"
                    self._active_leases += 1
                    self._fill_locked()
                    return lease
                if not any(state == "building" for state in self._states.values()):
                    failed_slots = [
                        slot for slot, state in self._states.items() if state == "failed"
                    ]
                    if failed_slots:
                        self._states[failed_slots[0]] = "empty"
                    self._fill_locked()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        "The temporary Python workspace could not be prepared in time. "
                        "Please try again shortly."
                    )
                self._condition.wait(remaining)
        raise RuntimeError("The Python sandbox pool is shutting down.")

    def release(self, lease: SandboxLease) -> None:
        """Mark a used-and-destroyed executor slot available for a fresh container."""
        with self._condition:
            if self._states.get(lease.slot) == "leased":
                self._states[lease.slot] = "empty"
                self._active_leases = max(0, self._active_leases - 1)
            self._fill_locked()
            self._condition.notify_all()

    def close(self) -> None:
        """Destroy idle containers during chat-service shutdown."""
        with self._condition:
            self._closed = True
            idle = list(self._ready)
            self._ready.clear()
            for slot, state in self._states.items():
                if state == "ready":
                    self._states[slot] = "empty"
            self._condition.notify_all()
        for lease in idle:
            self._safe_cleanup(lease.executor)
