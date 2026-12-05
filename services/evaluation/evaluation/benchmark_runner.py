"""
AskMe — Benchmark Runner
==========================
Orchestrates Ragas + NeMo Evaluator in a single evaluation run.

The runner:
1. Loads the requested dataset via :mod:`dataset_loader`.
2. Optionally enriches samples with live answers from the RAG pipeline.
3. Runs both evaluators concurrently (asyncio.gather).
4. Assembles a :class:`BenchmarkReport` and persists all runs.
5. Optionally flags metric regressions against the previous run.

It is called by:
* The FastAPI ``/evaluate/run`` endpoint (on-demand).
* The Temporal ``EvaluationWorkflow`` (scheduled / continuous).
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Sequence
from datetime import datetime, timezone

import yaml
from config.settings import SERVICE_CONFIG_DIR, LLMConfig
from src.features.evaluation.dataset_loader import load_dataset_by_name
from src.features.evaluation.nemo_evaluator import NemoEvaluatorClient
from src.features.evaluation.ragas_evaluator import RagasEvaluator
from src.features.evaluation.schemas import (
    BenchmarkReport,
    EvalRunResult,
    EvalSample,
    EvalStatus,
    MetricName,
    TriggerEvalRequest,
)
from src.features.evaluation.storage import EvalStorage, get_eval_storage
from src.shared.logging.logger import DebugLogger

_log = DebugLogger(class_name="BenchmarkRunner", main_feature="EVALUATION")
logger = logging.getLogger(__name__)

_CFG_PATH = SERVICE_CONFIG_DIR / "evaluation.yaml"


def _load_eval_config() -> dict:
    """Load evaluation.yaml, substituting ${ENV_VAR:-default} placeholders."""
    if not _CFG_PATH.exists():
        return {}
    with _CFG_PATH.open(encoding="utf-8") as fh:
        raw = fh.read()
    # Simple env-var substitution for ${VAR:-default} patterns
    import re

    def _sub(m: re.Match) -> str:
        """Substitute the configured values into a template."""
        var, _, default = m.group(1).partition(":-")
        return os.environ.get(var, default)

    raw = re.sub(r"\$\{([^}]+)\}", _sub, raw)
    return yaml.safe_load(raw) or {}


class BenchmarkRunner:
    """
    Coordinates a full evaluation cycle (Ragas + NeMo) for a given dataset.

    Parameters
    ----------
    storage:
        Pluggable storage backend.  Uses the configured backend if not passed.
    eval_config:
        Pre-parsed ``evaluation.yaml`` dict (loaded from disk if None).
    """

    def __init__(
        self,
        storage: EvalStorage | None = None,
        eval_config: dict | None = None,
    ) -> None:
        """Initialize the BenchmarkRunner instance."""
        self._cfg = dict(eval_config or _load_eval_config())
        self._llm_config = LLMConfig.model_validate(self._cfg.get("model") or {})
        storage_cfg = self._cfg.get("storage", {})
        self._storage = storage or get_eval_storage(
            backend=os.getenv(
                "EVAL_STORAGE_BACKEND", storage_cfg.get("backend", "json")
            ),
            json_dir=os.getenv(
                "EVAL_JSON_DIR",
                storage_cfg.get("json_dir", "data/eval_results"),
            ),
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_ragas_evaluator(
        self, model_name: str, metrics: Sequence[str] | None = None
    ) -> RagasEvaluator:
        """Build ragas evaluator."""
        ragas_cfg = self._cfg.get("ragas", {})
        all_metrics = ragas_cfg.get("metrics", ["faithfulness", "answer_relevancy"])
        requested = metrics or all_metrics
        metric_enums = []
        for m in requested:
            try:
                metric_enums.append(MetricName(m))
            except ValueError:
                _log.warning(f"[Runner] Unknown metric '{m}', skipping.")
        return RagasEvaluator(
            model_name=model_name,
            temperature=self._llm_config.temperature,
            max_tokens=self._llm_config.max_tokens,
            openai_base_url=self._llm_config.base_url,
            metrics=metric_enums or None,
        )

    def _build_nemo_client(self) -> NemoEvaluatorClient:
        """Build nemo client."""
        nemo_cfg = self._cfg.get("nemo_evaluator", {})
        return NemoEvaluatorClient(
            base_url=nemo_cfg.get("base_url"),
            request_timeout=float(nemo_cfg.get("timeout_seconds", 300)),
        )

    def _regression_check(
        self,
        current: EvalRunResult,
        threshold: float,
        previous_runs: list[EvalRunResult],
    ) -> list[str]:
        """Return list of metric names that regressed beyond *threshold*."""
        if not previous_runs:
            return []
        last = previous_runs[0]
        regressions = []
        for metric, score in current.aggregate_scores.items():
            prev = last.aggregate_scores.get(metric)
            if prev is not None and (prev - score) > threshold:
                regressions.append(
                    f"{metric}: {prev:.4f} → {score:.4f} (Δ={score - prev:.4f})"
                )
        return regressions

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run(
        self,
        request: TriggerEvalRequest,
        report_id: str | None = None,
    ) -> BenchmarkReport:
        """
        Execute a full evaluation cycle and return the :class:`BenchmarkReport`.

        Both Ragas and NeMo runs execute concurrently via ``asyncio.gather``.
        Results are persisted individually as they complete.
        """
        model_name = request.model_name or self._llm_config.model_name
        dataset_name = request.dataset_name

        _log.info(
            f"[Runner] Starting benchmark: dataset={dataset_name} model={model_name}"
        )

        # 1. Load samples
        samples: list[EvalSample] = load_dataset_by_name(
            dataset_name, eval_config=self._cfg
        )

        report = BenchmarkReport(
            report_id=report_id or "",
            created_at=datetime.now(timezone.utc),
        )

        ragas_cfg = self._cfg.get("ragas", {})
        nemo_cfg = self._cfg.get("nemo_evaluator", {})

        # 2. Build coroutines for enabled backends
        coros = []
        if ragas_cfg.get("enabled", True):
            evaluator = self._build_ragas_evaluator(model_name, request.metrics)
            coros.append(
                evaluator.run(
                    samples=samples,
                    dataset_name=dataset_name,
                )
            )

        if nemo_cfg.get("enabled", True):
            nemo_client = self._build_nemo_client()
            benchmarks = nemo_cfg.get(
                "benchmarks", [{"name": "custom_qa", "task": "qa"}]
            )
            for bench in benchmarks:
                coros.append(
                    nemo_client.run_benchmark(
                        samples=samples,
                        benchmark_name=bench.get("name", "custom_qa"),
                        task=bench.get("task", "qa"),
                        model_name=model_name,
                        num_few_shot=bench.get("num_few_shot", 0),
                        dataset_name=dataset_name,
                    )
                )

        # 3. Run concurrently
        run_results: list[EvalRunResult] = await asyncio.gather(
            *coros, return_exceptions=False
        )

        # 4. Persist & assemble report
        threshold = float(self._cfg.get("regression_threshold", 0.05))
        for index, run_result in enumerate(run_results):
            if report_id:
                # Activity retries must overwrite, not duplicate, persisted runs.
                run_result.run_id = f"{report_id}-{index}"
            await self._storage.save(run_result)
            report.add_run(run_result)

            # Regression check (compare against last 1 completed run of same backend)
            if run_result.status == EvalStatus.COMPLETED:
                previous = await self._storage.list_runs(
                    limit=5,
                    backend=str(run_result.backend),
                    status=EvalStatus.COMPLETED.value,
                )
                regressions = self._regression_check(
                    run_result, threshold, previous[1:]
                )
                if regressions:
                    _log.warning(
                        f"[Runner] REGRESSION detected in {run_result.backend}: "
                        + "; ".join(regressions)
                    )
                    run_result.metadata["regressions"] = regressions
                    await self._storage.save(run_result)

        _log.success(
            f"[Runner] Benchmark complete. "
            f"runs={len(report.runs)} summary={report.summary}"
        )
        return report

    async def get_run(self, run_id: str) -> EvalRunResult | None:
        """Retrieve a single run from storage."""
        return await self._storage.get(run_id)

    async def list_runs(
        self,
        limit: int = 50,
        backend: str | None = None,
        status: str | None = None,
    ) -> list[EvalRunResult]:
        """List recent evaluation runs from storage."""
        return await self._storage.list_runs(
            limit=limit, backend=backend, status=status
        )
