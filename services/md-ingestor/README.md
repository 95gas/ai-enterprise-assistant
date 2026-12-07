# Markdown ingestor

Document ingestion and batch deletion execute as the `ingest_document_activity`
and `delete_document_activity` Temporal activities on the `ask-md-ingestor`
task queue. The service process owns its Temporal poller; it no longer starts
process-local background work. Its HTTP surface is health/metrics plus
issuer-protected synchronous adapters retained only to drain old workflow
histories.

Set `TEMPORAL_ENABLED=true`, `TEMPORAL_ADDRESS`, and `TEMPORAL_NAMESPACE` for
the service. The orchestration worker schedules document workflows and retries
activities after worker restarts. Activity execution is at-least-once; indexing
and deletion operations must remain safe to retry. The worker restores S3-backed
markdown into per-activity temporary storage instead of relying on another pod's
filesystem.
