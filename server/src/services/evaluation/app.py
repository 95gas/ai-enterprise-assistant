"""
AskMe — Evaluation FastAPI Microservice
========================================
Exposes REST endpoints to trigger, monitor and retrieve LLM evaluation runs.

Endpoints
---------
POST /evaluate/ragas         Trigger a Ragas-only evaluation run.
POST /evaluate/nemo          Trigger a NeMo Evaluator-only run.
POST /evaluate/run           Trigger a full benchmark (Ragas + NeMo together).
GET  /evaluate/results       List recent runs (with optional filters).
GET  /evaluate/results/{id}  Get a single run by ID.
GET  /evaluate/health        Liveness check.

The service uses background tasks for async runs so the caller gets a
run_id immediately and can poll ``GET /evaluate/results/{id}``.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import List, Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from src.services.evaluation.schemas import (
    BenchmarkReport,
    EvalRunResult,
    EvalRunSummary,
    EvalStatus,
    EvaluatorBackend,
    MetricName,
    TriggerEvalRequest,
)
from src.services.evaluation.ragas_evaluator import RagasEvaluator
from src.services.evaluation.nemo_evaluator import NemoEvaluatorClient
from src.services.evaluation.benchmark_runner import BenchmarkRunner
from src.services.evaluation.dataset_loader import load_dataset_by_name
from src.services.evaluation.storage import get_eval_storage
from src.common.logging.logger import DebugLogger

_log = DebugLogger(class_name="EvalService", main_feature="EVALUATION")

app = FastAPI(
    title="AskMe — LLM Evaluation Service",
    description=(
        "Continuous LLM evaluation and benchmarking pipeline. "
        "Integrates Ragas (RAG quality) and NeMo Evaluator (model benchmarks)."
    ),
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Shared state — in-process storage for fast lookups (delegating to runner)
# ---------------------------------------------------------------------------

_runner = BenchmarkRunner()


# ---------------------------------------------------------------------------
# Background task helpers
# ---------------------------------------------------------------------------


async def _run_in_background(request: TriggerEvalRequest, report_id: str) -> None:
    """Execute a full benchmark run as a background task."""
    try:
        await _runner.run(request=request, report_id=report_id)
    except Exception as exc:
        _log.error(f"[EvalService] Background run failed: {exc}", exc_info=True)


async def _run_ragas_only(request: TriggerEvalRequest) -> EvalRunResult:
    """Execute Ragas-only evaluation and persist the result."""
    cfg = _runner._cfg
    model_name = request.model_name or _runner._llm_config.model_name
    evaluator = _runner._build_ragas_evaluator(model_name, request.metrics)
    samples = load_dataset_by_name(request.dataset_name, eval_config=cfg)
    result = await evaluator.run(samples=samples, dataset_name=request.dataset_name)
    await _runner._storage.save(result)
    return result


async def _run_nemo_only(request: TriggerEvalRequest) -> List[EvalRunResult]:
    """Execute NeMo-only evaluation for all configured benchmarks."""
    cfg = _runner._cfg
    model_name = request.model_name or _runner._llm_config.model_name
    nemo_client = _runner._build_nemo_client()
    samples = load_dataset_by_name(request.dataset_name, eval_config=cfg)
    nemo_cfg = cfg.get("nemo_evaluator", {})
    benchmarks = nemo_cfg.get("benchmarks", [{"name": "custom_qa", "task": "qa"}])

    coros = [
        nemo_client.run_benchmark(
            samples=samples,
            benchmark_name=b.get("name", "custom_qa"),
            task=b.get("task", "qa"),
            model_name=model_name,
            dataset_name=request.dataset_name,
        )
        for b in benchmarks
    ]
    results: List[EvalRunResult] = await asyncio.gather(*coros)
    for r in results:
        await _runner._storage.save(r)
    return results


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@app.get("/evaluate/health", tags=["Evaluation"])
async def health() -> dict:
    """Liveness probe."""
    return {"status": "ok", "service": "evaluation"}


@app.post(
    "/evaluate/ragas",
    response_model=EvalRunSummary,
    status_code=202,
    tags=["Evaluation"],
    summary="Trigger a Ragas RAG-quality evaluation",
)
async def trigger_ragas(
    request: TriggerEvalRequest,
    background_tasks: BackgroundTasks,
) -> EvalRunSummary:
    """
    Start a Ragas evaluation run.

    - ``async_run=true`` (default): returns immediately with the run_id.
    - ``async_run=false``: blocks until evaluation completes.
    """
    if request.async_run:
        # Kick off full benchmark in background (Ragas only via inline runner)
        only_ragas = TriggerEvalRequest(
            dataset_name=request.dataset_name,
            model_name=request.model_name,
            metrics=request.metrics,
            async_run=False,
        )
        report_id = str(uuid.uuid4())
        background_tasks.add_task(_run_in_background, only_ragas, report_id)
        return EvalRunSummary(
            run_id=report_id,
            backend=EvaluatorBackend.RAGAS.value,
            dataset_name=request.dataset_name,
            model_name=request.model_name or "default",
            status=EvalStatus.PENDING.value,
            started_at=None,
            finished_at=None,
            aggregate_scores={},
        )

    result = await _run_ragas_only(request)
    return EvalRunSummary(
        run_id=result.run_id,
        backend=result.backend
        if isinstance(result.backend, str)
        else result.backend.value,
        dataset_name=result.dataset_name,
        model_name=result.model_name,
        status=result.status if isinstance(result.status, str) else result.status.value,
        started_at=result.started_at,
        finished_at=result.finished_at,
        aggregate_scores=result.aggregate_scores,
    )


@app.post(
    "/evaluate/nemo",
    response_model=List[EvalRunSummary],
    status_code=202,
    tags=["Evaluation"],
    summary="Trigger NeMo Evaluator benchmarks",
)
async def trigger_nemo(
    request: TriggerEvalRequest,
    background_tasks: BackgroundTasks,
) -> List[EvalRunSummary]:
    """Start NeMo Evaluator benchmarks for the specified dataset."""
    if request.async_run:
        report_id = str(uuid.uuid4())
        background_tasks.add_task(_run_in_background, request, report_id)
        return [
            EvalRunSummary(
                run_id=report_id,
                backend=EvaluatorBackend.NEMO_EVALUATOR.value,
                dataset_name=request.dataset_name,
                model_name=request.model_name or "default",
                status=EvalStatus.PENDING.value,
                started_at=None,
                finished_at=None,
                aggregate_scores={},
            )
        ]

    results = await _run_nemo_only(request)
    return [
        EvalRunSummary(
            run_id=r.run_id,
            backend=r.backend if isinstance(r.backend, str) else r.backend.value,
            dataset_name=r.dataset_name,
            model_name=r.model_name,
            status=r.status if isinstance(r.status, str) else r.status.value,
            started_at=r.started_at,
            finished_at=r.finished_at,
            aggregate_scores=r.aggregate_scores,
        )
        for r in results
    ]


@app.post(
    "/evaluate/run",
    response_model=dict,
    status_code=202,
    tags=["Evaluation"],
    summary="Trigger a full benchmark (Ragas + NeMo)",
)
async def trigger_full_benchmark(
    request: TriggerEvalRequest,
    background_tasks: BackgroundTasks,
) -> dict:
    """
    Kick off a complete benchmark cycle (Ragas + NeMo concurrently).

    Returns a report_id. Poll ``GET /evaluate/results/{id}`` for status.
    """
    report_id = str(uuid.uuid4())
    if request.async_run:
        background_tasks.add_task(_run_in_background, request, report_id)
        return {"report_id": report_id, "status": "pending"}

    report = await _runner.run(request=request, report_id=report_id)
    return {
        "report_id": report.report_id,
        "status": "completed",
        "summary": report.summary,
    }


@app.get(
    "/evaluate/results",
    response_model=List[EvalRunSummary],
    tags=["Evaluation"],
    summary="List recent evaluation runs",
)
async def list_results(
    limit: int = Query(50, ge=1, le=200),
    backend: Optional[str] = Query(
        None, description="Filter by backend: ragas | nemo_evaluator"
    ),
    status: Optional[str] = Query(
        None, description="Filter by status: pending | running | completed | failed"
    ),
) -> List[EvalRunSummary]:
    """Return a paginated list of recent evaluation runs."""
    runs = await _runner.list_runs(limit=limit, backend=backend, status=status)
    return [
        EvalRunSummary(
            run_id=r.run_id,
            backend=r.backend if isinstance(r.backend, str) else r.backend.value,
            dataset_name=r.dataset_name,
            model_name=r.model_name,
            status=r.status if isinstance(r.status, str) else r.status.value,
            started_at=r.started_at,
            finished_at=r.finished_at,
            aggregate_scores=r.aggregate_scores,
        )
        for r in runs
    ]


@app.get(
    "/evaluate/results/{run_id}",
    response_model=EvalRunResult,
    tags=["Evaluation"],
    summary="Get a single evaluation run by ID",
)
async def get_result(run_id: str) -> EvalRunResult:
    """Retrieve full detail for a single evaluation run."""
    result = await _runner.get_run(run_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    return result
