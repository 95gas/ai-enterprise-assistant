"""
AskMe — NeMo Evaluator REST Client
====================================
NeMo Evaluator is an **NVIDIA microservice** (not a pip package).
This module implements a lightweight async HTTP client that speaks to
the NeMo Evaluator REST API.

References
----------
* NeMo Evaluator API: https://docs.nvidia.com/nemo/microservices/latest/evaluate/
* Default port: 8010 (configurable via NEMO_EVALUATOR_URL env var)

When NeMo Evaluator is not available the client gracefully degrades and
returns a FAILED result with a descriptive error — evaluation continues
with Ragas so the CI pipeline never hard-blocks.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import httpx

from src.features.evaluation.schemas import (
    EvalRunResult,
    EvalSample,
    EvalStatus,
    EvaluatorBackend,
    MetricName,
)
from src.shared.logging.logger import DebugLogger

logger = logging.getLogger(__name__)

_DEFAULT_NEMO_URL = "http://localhost:8010"
_CONNECT_TIMEOUT = 10.0  # seconds — fail fast if service not reachable


class NemoEvaluatorClient:
    """
    Async REST client for the NeMo Evaluator microservice.

    Parameters
    ----------
    base_url:
        Base URL of the running NeMo Evaluator instance.
        Reads ``NEMO_EVALUATOR_URL`` env var if not provided.
    api_key:
        Bearer token / API key (reads ``NEMO_EVALUATOR_API_KEY`` if omitted).
    request_timeout:
        Maximum seconds to wait for a job to complete.
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        request_timeout: float = 300.0,
    ) -> None:
        """Initialize the NemoEvaluatorClient instance."""
        self._base_url = (
            base_url or os.getenv("NEMO_EVALUATOR_URL", _DEFAULT_NEMO_URL)
        ).rstrip("/")
        self._api_key = api_key or os.getenv("NEMO_EVALUATOR_API_KEY", "")
        self._timeout = request_timeout
        self._log = DebugLogger(
            class_name=self.__class__.__name__,
            main_feature="EVALUATION",
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _headers(self) -> Dict[str, str]:
        """Build the HTTP headers for the evaluator request."""
        h: Dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._api_key:
            h["Authorization"] = f"Bearer {self._api_key}"
        return h

    async def _health_check(self, client: httpx.AsyncClient) -> bool:
        """Return True if the NeMo Evaluator service is reachable."""
        try:
            resp = await client.get(
                f"{self._base_url}/health",
                timeout=_CONNECT_TIMEOUT,
            )
            return resp.status_code == 200
        except (httpx.ConnectError, httpx.TimeoutException):
            return False

    async def _submit_job(
        self,
        client: httpx.AsyncClient,
        payload: Dict[str, Any],
    ) -> str:
        """Submit an evaluation job and return the job ID."""
        resp = await client.post(
            f"{self._base_url}/v1/evaluation",
            json=payload,
            headers=self._headers(),
            timeout=30.0,
        )
        resp.raise_for_status()
        return resp.json()["id"]

    async def _poll_job(
        self,
        client: httpx.AsyncClient,
        job_id: str,
        poll_interval: float = 5.0,
    ) -> Dict[str, Any]:
        """Poll the job until terminal state; return the full result dict."""
        deadline = asyncio.get_event_loop().time() + self._timeout
        while asyncio.get_event_loop().time() < deadline:
            resp = await client.get(
                f"{self._base_url}/v1/evaluation/{job_id}",
                headers=self._headers(),
                timeout=15.0,
            )
            resp.raise_for_status()
            data: Dict[str, Any] = resp.json()
            status = data.get("status", "")
            if status in ("COMPLETED", "FAILED", "CANCELLED"):
                return data
            await asyncio.sleep(poll_interval)

        raise TimeoutError(
            f"NeMo Evaluator job {job_id} did not complete within {self._timeout}s"
        )

    @staticmethod
    def _build_payload(
        samples: List[EvalSample],
        benchmark_name: str,
        task: str,
        model_name: str,
        num_few_shot: int = 0,
    ) -> Dict[str, Any]:
        """
        Build the NeMo Evaluator API request body.

        The API accepts a list of tasks; we wrap the samples as a custom
        ``qa`` task with inline data so no external dataset path is needed.
        """
        inline_data = [
            {
                "question": s.question,
                "reference_answer": s.ground_truth or "",
                "predicted_answer": s.answer,
                "context": " ".join(s.contexts),
            }
            for s in samples
        ]
        return {
            "name": benchmark_name,
            "tasks": [
                {
                    "type": task,
                    "data": inline_data,
                    "num_few_shot": num_few_shot,
                }
            ],
            "model": {"name": model_name},
        }

    @staticmethod
    def _extract_scores(job_result: Dict[str, Any]) -> Dict[str, float]:
        """Extract metric → score mapping from the NeMo Evaluator response."""
        scores: Dict[str, float] = {}
        tasks = job_result.get("results", {}).get("tasks", [])
        for task in tasks:
            for metric_name, value in task.get("metrics", {}).items():
                if isinstance(value, (int, float)):
                    scores[metric_name] = float(value)
        return scores

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run_benchmark(
        self,
        samples: List[EvalSample],
        benchmark_name: str = "custom_qa",
        task: str = "qa",
        model_name: str = "gpt-4o-mini",
        num_few_shot: int = 0,
        dataset_name: str = "unknown",
        run_id: Optional[str] = None,
    ) -> EvalRunResult:
        """
        Submit *samples* to NeMo Evaluator and await the result.

        Returns a completed or failed :class:`EvalRunResult`.
        """
        result = EvalRunResult(
            run_id=run_id or str(uuid.uuid4()),
            backend=EvaluatorBackend.NEMO_EVALUATOR,
            dataset_name=dataset_name,
            model_name=model_name,
            status=EvalStatus.RUNNING,
            started_at=datetime.utcnow(),
        )

        self._log.info(
            f"[NeMo] Starting benchmark={benchmark_name} "
            f"task={task} samples={len(samples)}"
        )

        async with httpx.AsyncClient() as client:
            # 1. Health-check
            if not await self._health_check(client):
                msg = (
                    f"NeMo Evaluator not reachable at {self._base_url}. "
                    "Set NEMO_EVALUATOR_URL to the running instance."
                )
                self._log.warning(f"[NeMo] {msg}")
                result.status = EvalStatus.FAILED
                result.error = msg
                result.finished_at = datetime.utcnow()
                return result

            try:
                # 2. Submit job
                payload = self._build_payload(
                    samples=samples,
                    benchmark_name=benchmark_name,
                    task=task,
                    model_name=model_name,
                    num_few_shot=num_few_shot,
                )
                job_id = await self._submit_job(client, payload)
                self._log.info(f"[NeMo] Job submitted: id={job_id}")

                # 3. Poll to completion
                job_result = await self._poll_job(client, job_id)

                if job_result.get("status") != "COMPLETED":
                    raise RuntimeError(
                        f"NeMo job ended with status={job_result.get('status')}: "
                        f"{job_result.get('error', 'unknown error')}"
                    )

                # 4. Extract scores
                result.aggregate_scores = self._extract_scores(job_result)
                result.sample_results = job_result.get("results", {}).get("tasks", [])
                result.status = EvalStatus.COMPLETED
                self._log.success(f"[NeMo] Completed: scores={result.aggregate_scores}")

            except Exception as exc:
                self._log.error(f"[NeMo] Benchmark failed: {exc}", exc_info=True)
                result.status = EvalStatus.FAILED
                result.error = str(exc)

        result.finished_at = datetime.utcnow()
        return result

    async def list_jobs(self, limit: int = 20) -> List[Dict[str, Any]]:
        """List recent NeMo Evaluator jobs (for debugging / dashboards)."""
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{self._base_url}/v1/evaluation",
                headers=self._headers(),
                params={"limit": limit},
                timeout=15.0,
            )
            resp.raise_for_status()
            return resp.json().get("items", [])
