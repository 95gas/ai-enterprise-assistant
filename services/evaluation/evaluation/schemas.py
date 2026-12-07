"""
Pydantic schemas for the AskMe evaluation pipeline.

Every evaluation run, sample, and benchmark report is typed here so that
all components (Ragas evaluator, NeMo Evaluator client, benchmark runner,
storage layer and FastAPI service) share one source of truth.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class EvalStatus(str, Enum):
    """Life-cycle state of an evaluation run."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class MetricName(str, Enum):
    """Supported RAG / LLM evaluation metrics."""

    # Ragas RAG metrics
    FAITHFULNESS = "faithfulness"
    ANSWER_RELEVANCY = "answer_relevancy"
    CONTEXT_PRECISION = "context_precision"
    CONTEXT_RECALL = "context_recall"
    CONTEXT_UTILIZATION = "context_utilization"
    # NeMo Evaluator model-level metrics
    MT_BENCH = "mt_bench"
    MMLU = "mmlu"
    CUSTOM_QA = "custom_qa"
    # Generic
    ACCURACY = "accuracy"
    F1 = "f1"
    EXACT_MATCH = "exact_match"


class EvaluatorBackend(str, Enum):
    """Which evaluation backend produced the result."""

    RAGAS = "ragas"
    NEMO_EVALUATOR = "nemo_evaluator"
    INTERNAL = "internal"


# ---------------------------------------------------------------------------
# Individual sample
# ---------------------------------------------------------------------------


class EvalSample(BaseModel):
    """
    One question/answer/context triple used as evaluation input.

    Mirrors the Ragas ``SingleTurnSample`` schema so samples can be fed
    to both backends without transformation.
    """

    sample_id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        description="Unique ID for this sample.",
    )
    question: str = Field(..., description="The user question.")
    answer: str = Field(..., description="The model-generated answer.")
    contexts: list[str] = Field(
        default_factory=list,
        description="Retrieved context chunks used to generate the answer.",
    )
    ground_truth: str | None = Field(
        None,
        description="Reference answer for recall/precision metrics.",
    )
    # Optional provenance link
    knowledge_source_ids: list[str] = Field(
        default_factory=list,
        description="KnowledgeSourceIDs of the retrieved chunks (provenance).",
    )
    metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Per-metric result
# ---------------------------------------------------------------------------


class MetricResult(BaseModel):
    """Score for a single metric on a single sample (or aggregate)."""

    metric: MetricName
    score: float = Field(..., ge=0.0, le=1.0)
    raw: dict[str, Any] | None = Field(
        None, description="Raw backend payload for debugging."
    )


# ---------------------------------------------------------------------------
# Evaluation run
# ---------------------------------------------------------------------------


class EvalRunResult(BaseModel):
    """
    Result of evaluating one dataset with one backend.

    Stored as a row in the ``evaluation_runs`` table and returned by the API.
    """

    run_id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        description="Unique evaluation run identifier.",
    )
    backend: EvaluatorBackend
    dataset_name: str = Field(..., description="Name of the test dataset used.")
    model_name: str = Field(..., description="LLM / embedding model under evaluation.")
    status: EvalStatus = EvalStatus.PENDING
    started_at: datetime | None = None
    finished_at: datetime | None = None

    # Aggregate metric scores (mean across all samples)
    aggregate_scores: dict[str, float] = Field(default_factory=dict)
    # Per-sample detail
    sample_results: list[dict[str, Any]] = Field(default_factory=list)

    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    class Config:
        use_enum_values = True


# ---------------------------------------------------------------------------
# Benchmark report (wraps multiple runs)
# ---------------------------------------------------------------------------


class BenchmarkReport(BaseModel):
    """
    Top-level report aggregating multiple evaluation runs (Ragas + NeMo).

    One report is produced per scheduler tick (nightly / on-demand).
    """

    report_id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
    )
    created_at: datetime = Field(default_factory=datetime.utcnow)
    runs: list[EvalRunResult] = Field(default_factory=list)
    summary: dict[str, Any] = Field(
        default_factory=dict,
        description="High-level digest: best/worst metrics, regression flags, etc.",
    )

    def add_run(self, run: EvalRunResult) -> None:
        """Append a completed run and refresh the summary."""
        self.runs.append(run)
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        """Recompute the summary from all attached runs."""
        all_scores: dict[str, list[float]] = {}
        for run in self.runs:
            for metric, score in run.aggregate_scores.items():
                all_scores.setdefault(metric, []).append(score)

        self.summary = {
            metric: {
                "mean": sum(scores) / len(scores),
                "min": min(scores),
                "max": max(scores),
            }
            for metric, scores in all_scores.items()
        }


# ---------------------------------------------------------------------------
# API request/response models
# ---------------------------------------------------------------------------


class TriggerEvalRequest(BaseModel):
    """Request body for POST /evaluate/ragas or /evaluate/nemo."""

    dataset_name: str = Field(
        "default",
        description="Name of the dataset defined in the evaluation service config.",
    )
    model_name: str | None = Field(
        None,
        description="Override the model to evaluate (uses config default if omitted).",
    )
    metrics: list[str] | None = Field(
        None,
        description="Subset of metrics to run. Runs all configured metrics if omitted.",
    )
    async_run: bool = Field(
        True,
        description="Return immediately with run_id if True; block until done if False.",
    )


class EvalRunSummary(BaseModel):
    """Lightweight run descriptor for list endpoints."""

    run_id: str
    backend: str
    dataset_name: str
    model_name: str
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    aggregate_scores: dict[str, float]
    status_url: str | None = Field(
        None, description="Poll this URL for a durable asynchronous workflow's status."
    )
