import os

from src.features.temporal.activities import (
    delete_document_activity,
    extract_document_activity,
    ingest_document_activity,
    run_evaluation_activity,
)
from src.features.temporal.config import temporal_enabled
from src.features.temporal.workflows import ALL_WORKFLOWS


async def run_microservices_worker(
    target: str | None = None,
    namespace: str | None = None,
    task_queue: str | None = None,
) -> None:
    """Run workflow orchestration and evaluation activities."""
    if not temporal_enabled():
        raise RuntimeError("Temporal orchestration is disabled.")

    try:
        from temporalio import activity
        from temporalio.client import Client
        from temporalio.worker import Worker
    except ImportError as exc:
        raise RuntimeError("The Temporal Python SDK is required.") from exc

    server_target = target or os.getenv("TEMPORAL_ADDRESS", "localhost:7233")
    client_namespace = namespace or os.getenv("TEMPORAL_NAMESPACE", "default")
    queue = task_queue or os.getenv(
        "TEMPORAL_MICROSERVICES_TASK_QUEUE", "ask-microservices"
    )

    client = await Client.connect(server_target, namespace=client_namespace)

    @activity.defn(name="extract_document_activity")
    async def legacy_extract_activity(payload: dict) -> dict:
        """Drain workflows created before service-bound activity queues."""
        return await extract_document_activity(payload)

    @activity.defn(name="ingest_document_activity")
    async def legacy_ingest_activity(payload: dict) -> dict:
        """Drain workflows created before service-bound activity queues."""
        return await ingest_document_activity(payload)

    @activity.defn(name="delete_document_activity")
    async def legacy_delete_activity(payload: dict) -> dict:
        """Drain workflows created before service-bound activity queues."""
        return await delete_document_activity(payload)

    @activity.defn(name="run_evaluation_activity")
    async def evaluation_activity(payload: dict) -> dict:
        """Run evaluation work as a Temporal activity."""
        return await run_evaluation_activity(payload)

    worker = Worker(
        client,
        task_queue=queue,
        workflows=ALL_WORKFLOWS,
        activities=[
            legacy_extract_activity,
            legacy_ingest_activity,
            legacy_delete_activity,
            evaluation_activity,
        ],
    )

    print(
        f"Starting Temporal microservices worker on queue '{queue}' connecting to '{server_target}'..."
    )
    await worker.run()


if __name__ == "__main__":
    import asyncio

    asyncio.run(run_microservices_worker())
