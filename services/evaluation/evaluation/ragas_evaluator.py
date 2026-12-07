"""
AskMe — Ragas Evaluator
========================
Wraps the **Ragas 0.3.x** library to evaluate the RAG pipeline on the
four canonical metrics: faithfulness, answer relevancy, context precision,
and context recall.

Design notes
------------
* Uses Ragas ``evaluate()`` with ``SingleTurnSample`` objects — the new
  API introduced in Ragas 0.3 (replaces the deprecated ``Dataset``-based API).
* LLM calls go through an ``AsyncOpenAI`` wrapper that is configured from
  ``config/settings.py`` so the same provider/key used by the main app is
  reused for evaluation.
* The evaluator is stateless; call ``run()`` as often as needed.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import List, Optional, Sequence

from ragas import evaluate, EvaluationDataset
from ragas.dataset_schema import SingleTurnSample
from ragas.metrics import (
    Faithfulness,
    AnswerRelevancy,
    ContextPrecision,
    ContextRecall,
)
from ragas.llms import LangchainLLMWrapper
from ragas.embeddings import LangchainEmbeddingsWrapper

from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from src.features.evaluation.schemas import (
    EvalRunResult,
    EvalSample,
    EvalStatus,
    EvaluatorBackend,
    MetricName,
)
from src.shared.logging.logger import DebugLogger

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metric registry — maps MetricName → ragas metric instance
# ---------------------------------------------------------------------------

_METRIC_CLASSES = {
    MetricName.FAITHFULNESS: Faithfulness,
    MetricName.ANSWER_RELEVANCY: AnswerRelevancy,
    MetricName.CONTEXT_PRECISION: ContextPrecision,
    MetricName.CONTEXT_RECALL: ContextRecall,
}

_DEFAULT_METRICS: List[MetricName] = [
    MetricName.FAITHFULNESS,
    MetricName.ANSWER_RELEVANCY,
    MetricName.CONTEXT_PRECISION,
    MetricName.CONTEXT_RECALL,
]


# ---------------------------------------------------------------------------
# Evaluator
# ---------------------------------------------------------------------------


class RagasEvaluator:
    """
    Runs Ragas RAG-quality evaluation over a list of :class:`EvalSample`.

    Parameters
    ----------
    model_name:
        OpenAI-compatible model identifier used for LLM-based metrics.
    openai_api_key:
        API key (read from env/settings if None).
    openai_base_url:
        Base URL for OpenAI-compatible endpoints (for example, OpenRouter).
    metrics:
        Subset of :class:`MetricName` to evaluate.  Defaults to all four
        core RAG metrics.
    """

    def __init__(
        self,
        model_name: str = "gpt-4o-mini",
        openai_api_key: Optional[str] = None,
        openai_base_url: Optional[str] = None,
        metrics: Optional[Sequence[MetricName]] = None,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
    ) -> None:
        """Initialize the RagasEvaluator instance."""
        self._model_name = model_name
        self._api_key = openai_api_key
        self._base_url = openai_base_url
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._requested_metrics: List[MetricName] = list(metrics or _DEFAULT_METRICS)
        self._log = DebugLogger(
            class_name=self.__class__.__name__,
            main_feature="EVALUATION",
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _build_ragas_llm(self) -> LangchainLLMWrapper:
        """Instantiate the LangChain ChatOpenAI adapter Ragas expects."""
        kwargs: dict = {"model": self._model_name, "temperature": self._temperature}
        if self._max_tokens is not None:
            kwargs["max_tokens"] = self._max_tokens
        if self._api_key:
            kwargs["openai_api_key"] = self._api_key
        if self._base_url:
            kwargs["openai_api_base"] = self._base_url
        return LangchainLLMWrapper(ChatOpenAI(**kwargs))

    def _build_ragas_embeddings(self) -> LangchainEmbeddingsWrapper:
        """Instantiate the LangChain OpenAI embeddings adapter."""
        kwargs: dict = {}
        if self._api_key:
            kwargs["openai_api_key"] = self._api_key
        if self._base_url:
            kwargs["openai_api_base"] = self._base_url
        return LangchainEmbeddingsWrapper(OpenAIEmbeddings(**kwargs))

    @staticmethod
    def _samples_to_ragas_dataset(samples: List[EvalSample]) -> EvaluationDataset:
        """Convert :class:`EvalSample` list to a Ragas ``EvaluationDataset``."""
        ragas_samples = [
            SingleTurnSample(
                user_input=s.question,
                response=s.answer,
                retrieved_contexts=s.contexts,
                reference=s.ground_truth or "",
            )
            for s in samples
        ]
        return EvaluationDataset(samples=ragas_samples)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run(
        self,
        samples: List[EvalSample],
        dataset_name: str = "unknown",
        run_id: Optional[str] = None,
    ) -> EvalRunResult:
        """
        Evaluate *samples* and return a fully-populated :class:`EvalRunResult`.

        The heavy ``evaluate()`` call is CPU/IO-bound and is offloaded to a
        thread so it does not block the event loop.
        """
        from src.features.evaluation.schemas import (
            EvalRunResult,
        )  # local import to avoid circular
        import uuid as _uuid

        result = EvalRunResult(
            run_id=run_id or str(_uuid.uuid4()),
            backend=EvaluatorBackend.RAGAS,
            dataset_name=dataset_name,
            model_name=self._model_name,
            status=EvalStatus.RUNNING,
            started_at=datetime.utcnow(),
        )

        self._log.info(
            f"[Ragas] Starting evaluation: dataset={dataset_name} "
            f"samples={len(samples)} metrics={self._requested_metrics}"
        )

        try:
            ragas_llm = self._build_ragas_llm()
            ragas_emb = self._build_ragas_embeddings()
            dataset = self._samples_to_ragas_dataset(samples)

            # Build metric instances, injecting the same LLM & embeddings
            metric_instances = []
            for m in self._requested_metrics:
                cls = _METRIC_CLASSES.get(m)
                if cls is None:
                    self._log.warning(f"[Ragas] Unknown metric {m}, skipping.")
                    continue
                try:
                    inst = cls(llm=ragas_llm, embeddings=ragas_emb)
                except TypeError:
                    # Some metrics (e.g. Faithfulness) don't accept embeddings
                    inst = cls(llm=ragas_llm)
                metric_instances.append(inst)

            # Run in thread pool — ragas.evaluate() is synchronous
            ragas_result = await asyncio.to_thread(
                evaluate,
                dataset=dataset,
                metrics=metric_instances,
            )

            # Extract scores from the result
            scores_df = ragas_result.to_pandas()
            metric_cols = [
                c
                for c in scores_df.columns
                if c
                not in {"user_input", "response", "retrieved_contexts", "reference"}
            ]
            aggregate: dict = {}
            sample_rows: list = []

            for _, row in scores_df.iterrows():
                row_dict: dict = {}
                for col in metric_cols:
                    val = row.get(col)
                    if val is not None and str(val) != "nan":
                        row_dict[col] = float(val)
                        aggregate.setdefault(col, []).append(float(val))
                sample_rows.append(row_dict)

            result.aggregate_scores = {
                k: sum(v) / len(v) for k, v in aggregate.items() if v
            }
            result.sample_results = sample_rows
            result.status = EvalStatus.COMPLETED
            self._log.success(
                f"[Ragas] Completed: aggregate_scores={result.aggregate_scores}"
            )

        except Exception as exc:
            self._log.error(f"[Ragas] Evaluation failed: {exc}", exc_info=True)
            result.status = EvalStatus.FAILED
            result.error = str(exc)

        result.finished_at = datetime.utcnow()
        return result
