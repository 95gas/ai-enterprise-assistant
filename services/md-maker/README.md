# Markdown maker

Markdown extraction executes as the `extract_document_activity` Temporal
activity on the `ask-md-maker` task queue. The service process owns both the
processor and its Temporal poller; it no longer accepts HTTP `/execute` jobs or
starts process-local background work. The HTTP surface is health/metrics plus
issuer-protected synchronous adapters retained only to drain old workflow
histories.

Set `TEMPORAL_ENABLED=true`, `TEMPORAL_ADDRESS`, and `TEMPORAL_NAMESPACE` for
the service. The orchestration worker schedules document workflows and retries
the activity if a worker process stops. Activity execution is at-least-once;
uploads are persisted under the destination bucket's `original/` prefix before
workflow start, and extracted markdown pages are stored in S3 before the
activity completes. Workers can restore both source and markdown from S3 after
a pod restart; document writes must still remain safe to retry.
