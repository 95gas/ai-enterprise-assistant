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

The service uses Temporal workflows for asynchronous runs; callers poll the
workflow status endpoint returned with each accepted request.
"""

from __future__ import annotations

import asyncio
import hmac
import os
import uuid

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from src.features.evaluation.benchmark_runner import BenchmarkRunner
from src.features.evaluation.dataset_loader import load_dataset_by_name
from src.features.evaluation.schemas import (
    EvalRunResult,
    EvalRunSummary,
    EvalStatus,
    EvaluatorBackend,
    TriggerEvalRequest,
)
from src.shared.logging.logger import DebugLogger

_log = DebugLogger(class_name="EvalService", main_feature="EVALUATION")

app = FastAPI(
    title="AskMe — LLM Evaluation Service",
    description=(
        "Continuous LLM evaluation and benchmarking pipeline. "
        "Integrates Ragas (RAG quality) and NeMo Evaluator (model benchmarks)."
    ),
    version="1.0.0",
)

@app.middleware("http")
async def require_evaluation_api_key(request, call_next):
    """Protect evaluation endpoints that can incur provider spend."""
    if request.url.path == "/evaluate/health":
        return await call_next(request)
    expected = os.getenv("EVALUATION_API_KEY", "")
    if not expected and os.getenv("APP_ENV", "").strip().lower() not in {
        "production",
        "prod",
    }:
        return await call_next(request)
    supplied = request.headers.get("X-Evaluation-API-Key", "")
    if not expected or not hmac.compare_digest(supplied, expected):
        return JSONResponse(
            status_code=401,
            content={"detail": "A valid evaluation API key is required."},
        )
    return await call_next(request)

# ---------------------------------------------------------------------------
# Shared state — in-process storage for fast lookups (delegating to runner)
# ---------------------------------------------------------------------------

_runner = BenchmarkRunner()


# ---------------------------------------------------------------------------
# Durable workflow helpers
# ---------------------------------------------------------------------------


async def _start_durable_evaluation(
    request: TriggerEvalRequest, backend: str = "full"
) -> str:
    """Start an evaluation workflow; never acknowledge process-local work."""
    try:
        from src.features.temporal.client import TemporalMicroserviceClient

        client = TemporalMicroserviceClient()
        return await client.start_evaluation(
            {
                "dataset_name": request.dataset_name,
                "model_name": request.model_name,
                "metrics": request.metrics,
                "backend": backend,
            }
        )
    except Exception as exc:
        _log.error(f"[EvalService] Unable to start Temporal evaluation: {exc}")
        raise HTTPException(
            status_code=503,
            detail="Evaluation workflow service is unavailable; no run was accepted.",
        ) from exc


async def _run_ragas_only(
    request: TriggerEvalRequest, run_id: str | None = None
) -> EvalRunResult:
    """Execute Ragas-only evaluation and persist the result."""
    cfg = _runner._cfg
    model_name = request.model_name or _runner._llm_config.model_name
    evaluator = _runner._build_ragas_evaluator(model_name, request.metrics)
    samples = load_dataset_by_name(request.dataset_name, eval_config=cfg)
    result = await evaluator.run(samples=samples, dataset_name=request.dataset_name)
    if run_id:
        result.run_id = run_id
    await _runner._storage.save(result)
    return result


async def _run_nemo_only(
    request: TriggerEvalRequest, run_id_prefix: str | None = None
) -> list[EvalRunResult]:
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
    results: list[EvalRunResult] = await asyncio.gather(*coros)
    for index, r in enumerate(results):
        if run_id_prefix:
            r.run_id = f"{run_id_prefix}-{index}"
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
) -> EvalRunSummary:
    """
    Start a Ragas evaluation run.

    - ``async_run=true`` (default): returns immediately with the run_id.
    - ``async_run=false``: blocks until evaluation completes.
    """
    if request.async_run:
        workflow_id = await _start_durable_evaluation(request, backend="ragas")
        return EvalRunSummary(
            run_id=workflow_id,
            backend=EvaluatorBackend.RAGAS.value,
            dataset_name=request.dataset_name,
            model_name=request.model_name or "default",
            status=EvalStatus.PENDING.value,
            started_at=None,
            finished_at=None,
            aggregate_scores={},
            status_url=f"/evaluate/workflows/{workflow_id}",
        )

    result = await _run_ragas_only(request, run_id=str(uuid.uuid4()))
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
    response_model=list[EvalRunSummary],
    status_code=202,
    tags=["Evaluation"],
    summary="Trigger NeMo Evaluator benchmarks",
)
async def trigger_nemo(
    request: TriggerEvalRequest,
) -> list[EvalRunSummary]:
    """Start NeMo Evaluator benchmarks for the specified dataset."""
    if request.async_run:
        workflow_id = await _start_durable_evaluation(request, backend="nemo")
        return [
            EvalRunSummary(
                run_id=workflow_id,
                backend=EvaluatorBackend.NEMO_EVALUATOR.value,
                dataset_name=request.dataset_name,
                model_name=request.model_name or "default",
                status=EvalStatus.PENDING.value,
                started_at=None,
                finished_at=None,
                aggregate_scores={},
                status_url=f"/evaluate/workflows/{workflow_id}",
            )
        ]

    results = await _run_nemo_only(request, run_id_prefix=str(uuid.uuid4()))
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
) -> dict:
    """
    Kick off a complete benchmark cycle (Ragas + NeMo concurrently).

    Returns a report_id. Poll ``GET /evaluate/results/{id}`` for status.
    """
    if request.async_run:
        workflow_id = await _start_durable_evaluation(request)
        return {
            "report_id": workflow_id,
            "status": "pending",
            "status_url": f"/evaluate/workflows/{workflow_id}",
        }

    report_id = str(uuid.uuid4())
    report = await _runner.run(request=request, report_id=report_id)
    return {
        "report_id": report.report_id,
        "status": "completed",
        "summary": report.summary,
    }


@app.get("/evaluate/workflows/{workflow_id}", tags=["Evaluation"])
async def get_evaluation_workflow(workflow_id: str) -> dict:
    """Return durable Temporal status and result for an accepted evaluation."""
    try:
        from src.features.temporal.client import TemporalMicroserviceClient

        client = await TemporalMicroserviceClient()._get_client()
        handle = client.get_workflow_handle(workflow_id)
        description = await handle.describe()
        status = description.status.name
        response = {"workflow_id": workflow_id, "status": status.lower()}
        if status == "COMPLETED":
            response["result"] = await handle.result()
        elif status in {"FAILED", "CANCELED", "TERMINATED", "TIMED_OUT"}:
            response["error"] = "Evaluation workflow did not complete successfully."
        return response
    except HTTPException:
        raise
    except Exception as exc:
        _log.error(f"[EvalService] Unable to read workflow status: {exc}")
        raise HTTPException(status_code=404, detail="Evaluation workflow not found.") from exc


@app.get(
    "/evaluate/results",
    response_model=list[EvalRunSummary],
    tags=["Evaluation"],
    summary="List recent evaluation runs",
)
async def list_results(
    limit: int = Query(50, ge=1, le=200),
    backend: str | None = Query(
        None, description="Filter by backend: ragas | nemo_evaluator"
    ),
    status: str | None = Query(
        None, description="Filter by status: pending | running | completed | failed"
    ),
) -> list[EvalRunSummary]:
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
