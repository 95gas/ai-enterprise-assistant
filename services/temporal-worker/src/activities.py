import asyncio
import os
from typing import Any

import httpx
from src.security.jwt_manager import jwt_manager

MD_MAKER_URL = os.getenv("MD_MAKER_URL", "http://localhost:8005")
MD_INGESTOR_URL = os.getenv("MD_INGESTOR_URL", "http://localhost:8006")
LEGACY_ACTIVITY_TIMEOUT_SECONDS = int(
    os.getenv("TEMPORAL_ACTIVITY_TIMEOUT_SECONDS", "3600")
)


async def _execute_legacy_service_activity(
    service_url: str, endpoint: str, payload: dict[str, Any], user: str
) -> dict[str, Any]:
    """Drain pre-queue-version workflow histories through a synchronous adapter.

    This compatibility activity is itself durable Temporal work. The service
    endpoint verifies the Temporal issuer and executes inline; it does not
    enqueue a FastAPI background callback.
    """
    from temporalio import activity

    info = activity.info()
    task_id = f"{info.workflow_id}:{info.activity_id}"
    internal_secret = os.getenv("TEMPORAL_ACTIVITY_JWT_SECRET") or os.getenv(
        "JWT_SECRET", ""
    )
    if len(internal_secret) < 32:
        raise RuntimeError("TEMPORAL_ACTIVITY_JWT_SECRET is not configured.")
    headers = {
        "Authorization": f"Bearer {jwt_manager.generate_jwt(user, 'temporal_orchestrator', signing_secret=internal_secret)}",
        "X-Temporal-Task-ID": task_id,
    }

    async def heartbeat() -> None:
        while True:
            await asyncio.sleep(15)
            activity.heartbeat(task_id)

    heartbeat_task = asyncio.create_task(heartbeat())
    timeout = httpx.Timeout(LEGACY_ACTIVITY_TIMEOUT_SECONDS, connect=10.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{service_url.rstrip('/')}{endpoint}",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            return response.json()
    finally:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass


async def extract_document_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """Compatibility implementation for workflow histories on the old queue."""
    mode = payload.get("mode", "full")
    if mode not in {"fast", "full"}:
        raise ValueError(f"Unsupported extraction mode: {mode}")
    return await _execute_legacy_service_activity(
        MD_MAKER_URL,
        f"/internal/execute/{mode}",
        {
            "docs_to_process": payload.get("docs_to_process", []),
            "socket_id": payload.get("socket_id"),
        },
        payload.get("user", "system"),
    )


async def ingest_document_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """Compatibility implementation for workflow histories on the old queue."""
    return await _execute_legacy_service_activity(
        MD_INGESTOR_URL,
        "/internal/execute",
        {
            "docs_to_ingest": payload.get("docs_to_ingest", []),
            "socket_id": payload.get("socket_id"),
        },
        payload.get("user", "system"),
    )


async def delete_document_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """Compatibility implementation for workflow histories on the old queue."""
    return await _execute_legacy_service_activity(
        MD_INGESTOR_URL,
        "/internal/execute/batch_delete",
        {"docs_to_delete": payload.get("docs_to_delete", [])},
        payload.get("user", "system"),
    )
async def run_evaluation_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Temporal activity that runs a full Ragas + NeMo evaluation benchmark.

    Returns a serialisable dict summarising the benchmark report.
    """
    from src.features.evaluation.benchmark_runner import BenchmarkRunner
    from src.features.evaluation.dataset_loader import load_dataset_by_name
    from src.features.evaluation.schemas import TriggerEvalRequest

    request = TriggerEvalRequest(
        dataset_name=payload.get("dataset_name", "default"),
        model_name=payload.get("model_name"),
        metrics=payload.get("metrics"),
        async_run=False,
    )

    runner = BenchmarkRunner()
    workflow_id = payload.get("workflow_id")
    backend = payload.get("backend", "full")
    if backend == "ragas":
        model_name = request.model_name or runner._llm_config.model_name
        evaluator = runner._build_ragas_evaluator(model_name, request.metrics)
        samples = load_dataset_by_name(request.dataset_name, eval_config=runner._cfg)
        result = await evaluator.run(
            samples=samples, dataset_name=request.dataset_name
        )
        result.run_id = f"{workflow_id}-ragas"
        await runner._storage.save(result)
        return {"workflow_id": workflow_id, "runs": [result.model_dump(mode="json")]}
    if backend == "nemo":
        model_name = request.model_name or runner._llm_config.model_name
        nemo_client = runner._build_nemo_client()
        samples = load_dataset_by_name(request.dataset_name, eval_config=runner._cfg)
        benchmarks = runner._cfg.get("nemo_evaluator", {}).get(
            "benchmarks", [{"name": "custom_qa", "task": "qa"}]
        )
        results = await asyncio.gather(
            *[
                nemo_client.run_benchmark(
                    samples=samples,
                    benchmark_name=benchmark.get("name", "custom_qa"),
                    task=benchmark.get("task", "qa"),
                    model_name=model_name,
                    dataset_name=request.dataset_name,
                )
                for benchmark in benchmarks
            ]
        )
        for index, result in enumerate(results):
            result.run_id = f"{workflow_id}-nemo-{index}"
            await runner._storage.save(result)
        return {
            "workflow_id": workflow_id,
            "runs": [result.model_dump(mode="json") for result in results],
        }
    report = await runner.run(request=request, report_id=workflow_id)

    return {
        "report_id": report.report_id,
        "runs": len(report.runs),
        "summary": report.summary,
        "statuses": {r.run_id: str(r.status) for r in report.runs},
    }
