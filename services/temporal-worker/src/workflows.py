from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    import os

    LEGACY_ACTIVITY_TIMEOUT = timedelta(
        seconds=int(os.getenv("TEMPORAL_ACTIVITY_TIMEOUT_SECONDS", "900"))
    )
    ACTIVITY_TIMEOUT = timedelta(
        seconds=int(os.getenv("TEMPORAL_ACTIVITY_TIMEOUT_SECONDS", "3600"))
    )
    ACTIVITY_HEARTBEAT_TIMEOUT = timedelta(
        seconds=int(os.getenv("TEMPORAL_ACTIVITY_HEARTBEAT_TIMEOUT_SECONDS", "120"))
    )

DEFAULT_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=60),
    maximum_attempts=3,
)


async def _execute_document_activity(
    activity_name: str,
    payload: dict[str, Any],
    service_task_queue: str,
    use_service_activity_queues: bool,
) -> dict[str, Any]:
    """Preserve old histories while routing new activities to service workers."""
    if not use_service_activity_queues:
        return await workflow.execute_activity(
            activity_name,
            payload,
            start_to_close_timeout=LEGACY_ACTIVITY_TIMEOUT,
            retry_policy=DEFAULT_RETRY_POLICY,
        )
    return await workflow.execute_activity(
        activity_name,
        payload,
        start_to_close_timeout=ACTIVITY_TIMEOUT,
        retry_policy=DEFAULT_RETRY_POLICY,
        task_queue=service_task_queue,
        heartbeat_timeout=ACTIVITY_HEARTBEAT_TIMEOUT,
    )


@workflow.defn(name="document-ingestion-workflow")
class DocumentIngestionWorkflow:
    """
    Coordinates full end-to-end document ingestion:
    1. Extract Markdown from raw files (md_maker).
    2. Delete previous versions or failed artifacts if required.
    3. Chunk, embed, and index into Neo4j and S3 (md_ingestor).
    """

    @workflow.run
    async def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Run the requested value."""
        use_service_activity_queues = workflow.patched(
            "document-service-activity-queues"
        )
        user = payload.get("user", "system")
        socket_id = payload.get("socket_id")
        docs_to_process = payload.get("docs_to_process", [])

        results: dict[str, Any] = {
            "status": "COMPLETED",
            "extracted": [],
            "extraction_failed": [],
            "docs_succeeded": [],
            "docs_failed": [],
            "docs_cancelled": [],
            "docs_deleted": [],
        }

        # Extract each configured mode separately; a single upload can mix fast and full processing.
        extraction_results = []
        default_mode = payload.get("mode", "full")
        for doc in docs_to_process:
            mode = (doc.get("processing") or {}).get("method", default_mode)
            if mode not in {"fast", "full"}:
                raise ValueError(f"Unsupported extraction mode: {mode}")

        for mode in ("fast", "full"):
            batch = [
                doc
                for doc in docs_to_process
                if (doc.get("processing") or {}).get("method", default_mode) == mode
            ]
            if not batch:
                continue
            extraction_results.append(
                await _execute_document_activity(
                    "extract_document_activity",
                    {
                        "docs_to_process": batch,
                        "mode": mode,
                        "user": user,
                        "socket_id": socket_id,
                    },
                    "ask-md-maker",
                    use_service_activity_queues,
                )
            )

        docs_to_ingest = [
            doc
            for result in extraction_results
            for doc in result.get("docs_to_ingest", [])
        ]
        docs_to_delete = [
            doc
            for result in extraction_results
            for doc in result.get("docs_to_delete", [])
        ]
        results["docs_cancelled"].extend(
            name
            for result in extraction_results
            for name in result.get("docs_cancelled", [])
        )
        results["extracted"] = docs_to_ingest
        results["extraction_failed"] = docs_to_delete

        # Step 2: Handle deletions if specified
        if docs_to_delete:
            delete_result = await _execute_document_activity(
                "delete_document_activity",
                {
                    "docs_to_delete": docs_to_delete,
                    "user": user,
                },
                "ask-md-ingestor",
                use_service_activity_queues,
            )
            results["docs_deleted"].extend(delete_result.get("docs_succeeded", []))

        # Step 3: Ingest extracted markdown
        if docs_to_ingest:
            ingest_result = await _execute_document_activity(
                "ingest_document_activity",
                {
                    "docs_to_ingest": docs_to_ingest,
                    "user": user,
                    "socket_id": socket_id,
                },
                "ask-md-ingestor",
                use_service_activity_queues,
            )
            results["docs_succeeded"].extend(ingest_result.get("docs_succeeded", []))
            results["docs_failed"].extend(ingest_result.get("docs_failed", []))
            results["docs_cancelled"].extend(ingest_result.get("docs_cancelled", []))

        return results


@workflow.defn(name="document-batch-delete-workflow")
class DocumentBatchDeleteWorkflow:
    """Coordinates batch deletion of documents across Neo4j and S3."""

    @workflow.run
    async def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Run the requested value."""
        user = payload.get("user", "system")
        docs_to_delete = payload.get("docs_to_delete", [])

        use_service_activity_queues = workflow.patched(
            "document-service-activity-queues"
        )
        return await _execute_document_activity(
            "delete_document_activity",
            {
                "docs_to_delete": docs_to_delete,
                "user": user,
            },
            "ask-md-ingestor",
            use_service_activity_queues,
        )


@workflow.defn(name="document-extraction-workflow")
class DocumentExtractionWorkflow:
    """Coordinates standalone document extraction."""

    @workflow.run
    async def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Run the requested value."""
        user = payload.get("user", "system")
        mode = payload.get("mode", "full")
        docs_to_process = payload.get("docs_to_process", [])

        use_service_activity_queues = workflow.patched(
            "document-service-activity-queues"
        )
        return await _execute_document_activity(
            "extract_document_activity",
            {
                "docs_to_process": docs_to_process,
                "mode": mode,
                "user": user,
            },
            "ask-md-maker",
            use_service_activity_queues,
        )


@workflow.defn(name="evaluation-workflow")
class EvaluationWorkflow:
    """
    Temporal workflow for continuous / scheduled LLM evaluation.

    Runs both Ragas and NeMo Evaluator benchmarks for a given dataset
    and stores results via the evaluation storage layer.

    Payload keys
    ------------
    dataset_name : str   Dataset key from evaluation.yaml (default: "default").
    model_name   : str   Override the LLM to evaluate (optional).
    metrics      : list  Subset of metrics to run (optional).
    """

    @workflow.run
    async def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Run the requested value."""
        evaluation_payload = {
            "dataset_name": payload.get("dataset_name", "default"),
            "model_name": payload.get("model_name"),
            "metrics": payload.get("metrics"),
            "backend": payload.get("backend", "full"),
            "workflow_id": workflow.info().workflow_id,
        }
        return await workflow.execute_activity(
            "run_evaluation_activity",
            evaluation_payload,
            start_to_close_timeout=ACTIVITY_TIMEOUT,
            retry_policy=DEFAULT_RETRY_POLICY,
        )


ALL_WORKFLOWS = [
    DocumentIngestionWorkflow,
    DocumentBatchDeleteWorkflow,
    DocumentExtractionWorkflow,
    EvaluationWorkflow,
]
