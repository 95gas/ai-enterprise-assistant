"""
Tests for the AskMe evaluation pipeline.

Covers:
  - EvalSample / EvalRunResult / BenchmarkReport schema validation
  - JsonEvalStorage: save, get, list_runs with filters
  - RagasEvaluator: mocked ragas.evaluate(), metric extraction
  - NemoEvaluatorClient: health-check fallback, job submit/poll, score extraction
  - BenchmarkRunner: concurrent dispatch, regression detection
  - DatasetLoader: load from YAML
  - FastAPI evaluation endpoints: Ragas, NeMo, full run, list, get
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from src.features.evaluation.schemas import (
    BenchmarkReport,
    EvalRunResult,
    EvalSample,
    EvalStatus,
    EvaluatorBackend,
    MetricName,
    TriggerEvalRequest,
)
from src.features.evaluation.storage import JsonEvalStorage
from src.features.evaluation.dataset_loader import load_dataset


# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture
def sample() -> EvalSample:
    """Provide a sample evaluation record."""
    return EvalSample(
        question="What is AskMe?",
        answer="AskMe is an enterprise AI assistant.",
        contexts=["AskMe is an AI platform.", "It supports RAG-based retrieval."],
        ground_truth="AskMe is an enterprise AI assistant platform.",
    )


@pytest.fixture
def completed_run(sample: EvalSample) -> EvalRunResult:
    """Provide a completed evaluation run fixture."""
    return EvalRunResult(
        run_id=str(uuid.uuid4()),
        backend=EvaluatorBackend.RAGAS,
        dataset_name="test_dataset",
        model_name="gpt-4o-mini",
        status=EvalStatus.COMPLETED,
        started_at=datetime.utcnow(),
        finished_at=datetime.utcnow(),
        aggregate_scores={"faithfulness": 0.85, "answer_relevancy": 0.92},
        sample_results=[{"faithfulness": 0.85, "answer_relevancy": 0.92}],
    )


@pytest.fixture
def tmp_storage(tmp_path: Path) -> JsonEvalStorage:
    """Provide temporary evaluation storage for the test."""
    return JsonEvalStorage(root_dir=str(tmp_path))


# =============================================================================
# Schema tests
# =============================================================================


class TestSchemas:
    def test_eval_sample_defaults(self, sample: EvalSample) -> None:
        """Test that eval sample defaults."""
        assert sample.sample_id  # auto-generated UUID
        assert len(sample.contexts) == 2

    def test_eval_run_result_defaults(self) -> None:
        """Test that eval run result defaults."""
        run = EvalRunResult(
            backend=EvaluatorBackend.RAGAS,
            dataset_name="ds",
            model_name="model",
        )
        assert run.status == EvalStatus.PENDING
        assert run.run_id  # auto-generated

    def test_benchmark_report_refresh_summary(
        self, completed_run: EvalRunResult
    ) -> None:
        """Test that benchmark report refresh summary."""
        report = BenchmarkReport()
        report.add_run(completed_run)
        assert "faithfulness" in report.summary
        assert report.summary["faithfulness"]["mean"] == pytest.approx(0.85)

    def test_benchmark_report_multiple_runs(self) -> None:
        """Test that benchmark report multiple runs."""
        report = BenchmarkReport()
        for score in [0.8, 0.9]:
            run = EvalRunResult(
                backend=EvaluatorBackend.RAGAS,
                dataset_name="ds",
                model_name="model",
                status=EvalStatus.COMPLETED,
                aggregate_scores={"faithfulness": score},
            )
            report.add_run(run)
        assert report.summary["faithfulness"]["mean"] == pytest.approx(0.85)
        assert report.summary["faithfulness"]["min"] == pytest.approx(0.8)
        assert report.summary["faithfulness"]["max"] == pytest.approx(0.9)

    def test_trigger_eval_request_defaults(self) -> None:
        """Test that trigger eval request defaults."""
        req = TriggerEvalRequest(dataset_name="default")
        assert req.async_run is True
        assert req.metrics is None


# =============================================================================
# Storage tests
# =============================================================================


class TestJsonEvalStorage:
    @pytest.mark.asyncio
    async def test_save_and_get(
        self, tmp_storage: JsonEvalStorage, completed_run: EvalRunResult
    ) -> None:
        """Test that save and get."""
        await tmp_storage.save(completed_run)
        retrieved = await tmp_storage.get(completed_run.run_id)
        assert retrieved is not None
        assert retrieved.run_id == completed_run.run_id
        assert retrieved.aggregate_scores["faithfulness"] == pytest.approx(0.85)

    @pytest.mark.asyncio
    async def test_get_missing_returns_none(self, tmp_storage: JsonEvalStorage) -> None:
        """Test that get missing returns none."""
        result = await tmp_storage.get("nonexistent-id")
        assert result is None

    @pytest.mark.asyncio
    async def test_list_runs_all(
        self, tmp_storage: JsonEvalStorage, completed_run: EvalRunResult
    ) -> None:
        """Test that list runs all."""
        second = EvalRunResult(
            backend=EvaluatorBackend.NEMO_EVALUATOR,
            dataset_name="ds2",
            model_name="model",
            status=EvalStatus.FAILED,
        )
        await tmp_storage.save(completed_run)
        await tmp_storage.save(second)
        runs = await tmp_storage.list_runs(limit=10)
        assert len(runs) == 2

    @pytest.mark.asyncio
    async def test_list_runs_filter_backend(
        self, tmp_storage: JsonEvalStorage, completed_run: EvalRunResult
    ) -> None:
        """Test that list runs filter backend."""
        await tmp_storage.save(completed_run)
        nemo_run = EvalRunResult(
            backend=EvaluatorBackend.NEMO_EVALUATOR,
            dataset_name="ds",
            model_name="model",
        )
        await tmp_storage.save(nemo_run)
        runs = await tmp_storage.list_runs(backend="ragas")
        assert all(r.backend == "ragas" for r in runs)

    @pytest.mark.asyncio
    async def test_save_overwrites_existing(
        self, tmp_storage: JsonEvalStorage, completed_run: EvalRunResult
    ) -> None:
        """Test that save overwrites existing."""
        await tmp_storage.save(completed_run)
        completed_run.aggregate_scores["faithfulness"] = 0.99
        await tmp_storage.save(completed_run)
        retrieved = await tmp_storage.get(completed_run.run_id)
        assert retrieved.aggregate_scores["faithfulness"] == pytest.approx(0.99)


# =============================================================================
# Dataset loader tests
# =============================================================================


class TestDatasetLoader:
    def test_load_default_dataset(self) -> None:
        """Load the bundled default.yaml dataset."""
        samples = load_dataset("config/evaluation/datasets/default.yaml")
        assert len(samples) >= 1
        for s in samples:
            assert s.question
            assert s.ground_truth

    def test_load_missing_raises(self) -> None:
        """Test that load missing raises."""
        with pytest.raises(FileNotFoundError):
            load_dataset("config/evaluation/datasets/nonexistent.yaml")


# =============================================================================
# Ragas evaluator tests (mocked)
# =============================================================================


class TestRagasEvaluator:
    @pytest.mark.asyncio
    async def test_run_success(self, sample: EvalSample) -> None:
        """RagasEvaluator.run() correctly parses a mocked ragas result."""
        import pandas as pd
        from src.features.evaluation.ragas_evaluator import RagasEvaluator

        mock_df = pd.DataFrame(
            [
                {
                    "user_input": sample.question,
                    "response": sample.answer,
                    "retrieved_contexts": sample.contexts,
                    "reference": sample.ground_truth,
                    "faithfulness": 0.9,
                    "answer_relevancy": 0.88,
                }
            ]
        )

        mock_result = MagicMock()
        mock_result.to_pandas.return_value = mock_df

        evaluator = RagasEvaluator(
            model_name="gpt-4o-mini",
            metrics=[MetricName.FAITHFULNESS, MetricName.ANSWER_RELEVANCY],
        )

        with (
            patch(
                "src.features.evaluation.ragas_evaluator.evaluate",
                return_value=mock_result,
            ),
            patch.object(evaluator, "_build_ragas_llm", return_value=MagicMock()),
            patch.object(
                evaluator, "_build_ragas_embeddings", return_value=MagicMock()
            ),
        ):
            result = await evaluator.run(samples=[sample], dataset_name="test")

        assert result.status == EvalStatus.COMPLETED
        assert result.aggregate_scores.get("faithfulness") == pytest.approx(0.9)
        assert result.aggregate_scores.get("answer_relevancy") == pytest.approx(0.88)

    @pytest.mark.asyncio
    async def test_run_failure_returns_failed_status(self, sample: EvalSample) -> None:
        """When ragas.evaluate() raises, run() returns FAILED status."""
        from src.features.evaluation.ragas_evaluator import RagasEvaluator

        evaluator = RagasEvaluator(model_name="gpt-4o-mini")

        with (
            patch.object(evaluator, "_build_ragas_llm", return_value=MagicMock()),
            patch.object(
                evaluator, "_build_ragas_embeddings", return_value=MagicMock()
            ),
            patch(
                "src.features.evaluation.ragas_evaluator.evaluate",
                side_effect=RuntimeError("API error"),
            ),
        ):
            result = await evaluator.run(samples=[sample], dataset_name="test")

        assert result.status == EvalStatus.FAILED
        assert "API error" in result.error

    def test_samples_to_ragas_dataset(self, sample: EvalSample) -> None:
        """EvalSample → Ragas SingleTurnSample conversion."""
        from src.features.evaluation.ragas_evaluator import RagasEvaluator

        evaluator = RagasEvaluator()
        dataset = evaluator._samples_to_ragas_dataset([sample])
        assert len(dataset.samples) == 1
        assert dataset.samples[0].user_input == sample.question


# =============================================================================
# NeMo Evaluator client tests (mocked)
# =============================================================================


class TestNemoEvaluatorClient:
    @pytest.mark.asyncio
    async def test_health_check_failure_returns_failed(
        self, sample: EvalSample
    ) -> None:
        """When the service is unreachable, the run should fail gracefully."""
        from src.features.evaluation.nemo_evaluator import NemoEvaluatorClient
        import httpx

        client = NemoEvaluatorClient(base_url="http://localhost:9999")
        with patch("httpx.AsyncClient.get", side_effect=httpx.ConnectError("refused")):
            result = await client.run_benchmark(samples=[sample], dataset_name="test")
        assert result.status == EvalStatus.FAILED
        assert (
            "not reachable" in (result.error or "").lower() or result.error is not None
        )

    @pytest.mark.asyncio
    async def test_run_benchmark_success(self, sample: EvalSample) -> None:
        """Full happy-path: health OK → submit → poll → extract scores."""
        from src.features.evaluation.nemo_evaluator import NemoEvaluatorClient

        health_resp = MagicMock(status_code=200)
        submit_resp = MagicMock(status_code=200)
        submit_resp.json.return_value = {"id": "job-123"}
        poll_resp = MagicMock(status_code=200)
        poll_resp.json.return_value = {
            "status": "COMPLETED",
            "results": {"tasks": [{"metrics": {"accuracy": 0.75, "f1": 0.80}}]},
        }

        nemo_client = NemoEvaluatorClient(base_url="http://mock:8010")

        with (
            patch.object(
                nemo_client, "_health_check", new=AsyncMock(return_value=True)
            ),
            patch.object(
                nemo_client, "_submit_job", new=AsyncMock(return_value="job-123")
            ),
            patch.object(
                nemo_client, "_poll_job", new=AsyncMock(return_value=poll_resp.json())
            ),
        ):
            result = await nemo_client.run_benchmark(samples=[sample])

        assert result.status == EvalStatus.COMPLETED
        assert result.aggregate_scores.get("accuracy") == pytest.approx(0.75)
        assert result.aggregate_scores.get("f1") == pytest.approx(0.80)

    def test_build_payload_structure(self, sample: EvalSample) -> None:
        """_build_payload produces the expected NeMo API shape."""
        from src.features.evaluation.nemo_evaluator import NemoEvaluatorClient

        payload = NemoEvaluatorClient._build_payload(
            samples=[sample],
            benchmark_name="custom_qa",
            task="qa",
            model_name="llama-3",
        )
        assert payload["name"] == "custom_qa"
        assert len(payload["tasks"]) == 1
        assert payload["tasks"][0]["type"] == "qa"
        assert len(payload["tasks"][0]["data"]) == 1


# =============================================================================
# Benchmark runner tests
# =============================================================================


class TestBenchmarkRunner:
    @pytest.fixture
    def eval_config(self, tmp_path: Path) -> Dict:
        """Provide the evaluation configuration fixture."""
        return {
            "model": {
                "model_name": "gpt-4o-mini",
                "provider": "openrouter",
                "base_url": "https://openrouter.ai/api/v1",
                "temperature": 0.25,
                "max_tokens": 1024,
            },
            "ragas": {"enabled": True, "metrics": ["faithfulness", "answer_relevancy"]},
            "nemo_evaluator": {"enabled": False},  # Disable NeMo so no HTTP calls
            "datasets": {
                "test_ds": {"path": "config/evaluation/datasets/default.yaml"}
            },
            "storage": {"backend": "json", "json_dir": str(tmp_path)},
            "regression_threshold": 0.05,
        }

    @pytest.fixture
    def runner(self, eval_config: Dict, tmp_path: Path) -> "BenchmarkRunner":
        """Provide the benchmark runner fixture."""
        from src.features.evaluation.benchmark_runner import BenchmarkRunner

        storage = JsonEvalStorage(root_dir=str(tmp_path))
        return BenchmarkRunner(storage=storage, eval_config=eval_config)

    def test_ragas_evaluator_uses_shared_llm_settings(
        self, runner: "BenchmarkRunner", monkeypatch
    ) -> None:
        """Test that ragas evaluator uses shared llm settings."""
        import src.features.evaluation.benchmark_runner as benchmark_runner

        captured = {}

        class FakeRagasEvaluator:
            def __init__(self, **kwargs):
                """Initialize this test helper."""
                captured.update(kwargs)

        monkeypatch.setattr(benchmark_runner, "RagasEvaluator", FakeRagasEvaluator)
        runner._build_ragas_evaluator("override")

        assert captured["model_name"] == "override"
        assert captured["temperature"] == 0.25
        assert captured["max_tokens"] == 1024
        assert captured["openai_base_url"] == "https://openrouter.ai/api/v1"

    @pytest.mark.asyncio
    async def test_run_produces_report(self, runner: "BenchmarkRunner") -> None:
        """Full runner with mocked Ragas produces a BenchmarkReport."""
        import pandas as pd
        from src.features.evaluation.ragas_evaluator import RagasEvaluator

        mock_df = pd.DataFrame(
            [
                {
                    "faithfulness": 0.9,
                    "answer_relevancy": 0.85,
                }
            ]
        )
        mock_result = MagicMock()
        mock_result.to_pandas.return_value = mock_df

        with (
            patch(
                "src.features.evaluation.ragas_evaluator.evaluate",
                return_value=mock_result,
            ),
            patch.object(RagasEvaluator, "_build_ragas_llm", return_value=MagicMock()),
            patch.object(
                RagasEvaluator, "_build_ragas_embeddings", return_value=MagicMock()
            ),
        ):
            request = TriggerEvalRequest(dataset_name="test_ds", async_run=False)
            report = await runner.run(request=request)

        assert isinstance(report, BenchmarkReport)
        assert len(report.runs) >= 1
        assert report.summary  # non-empty

    @pytest.mark.asyncio
    async def test_regression_detection(self, runner: "BenchmarkRunner") -> None:
        """Regression check flags drops > threshold."""
        current = EvalRunResult(
            backend=EvaluatorBackend.RAGAS,
            dataset_name="ds",
            model_name="model",
            status=EvalStatus.COMPLETED,
            aggregate_scores={"faithfulness": 0.70},
        )
        previous = EvalRunResult(
            backend=EvaluatorBackend.RAGAS,
            dataset_name="ds",
            model_name="model",
            status=EvalStatus.COMPLETED,
            aggregate_scores={"faithfulness": 0.90},
        )
        regressions = runner._regression_check(current, 0.05, [previous])
        assert len(regressions) == 1
        assert "faithfulness" in regressions[0]

    @pytest.mark.asyncio
    async def test_no_regression_when_within_threshold(
        self, runner: "BenchmarkRunner"
    ) -> None:
        """Test that no regression when within threshold."""
        current = EvalRunResult(
            backend=EvaluatorBackend.RAGAS,
            dataset_name="ds",
            model_name="model",
            status=EvalStatus.COMPLETED,
            aggregate_scores={"faithfulness": 0.88},
        )
        previous = EvalRunResult(
            backend=EvaluatorBackend.RAGAS,
            dataset_name="ds",
            model_name="model",
            status=EvalStatus.COMPLETED,
            aggregate_scores={"faithfulness": 0.90},
        )
        regressions = runner._regression_check(current, 0.05, [previous])
        assert len(regressions) == 0


# =============================================================================
# FastAPI endpoint tests
# =============================================================================


class TestEvalAPI:
    @pytest.fixture
    def client(self, tmp_path: Path):
        """Provide the test client fixture."""
        from fastapi.testclient import TestClient
        from src.features.evaluation import app as eval_app

        # Patch the shared runner with a tmp-storage version
        import src.features.evaluation.app as eval_app_module

        storage = JsonEvalStorage(root_dir=str(tmp_path))
        eval_app_module._runner = eval_app_module._runner.__class__(
            storage=storage,
        )
        return TestClient(eval_app_module.app)

    def test_health_endpoint(self, client) -> None:
        """Test that health endpoint."""
        resp = client.get("/evaluate/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

    def test_list_results_empty(self, client) -> None:
        """Test that list results empty."""
        resp = client.get("/evaluate/results")
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    def test_get_result_not_found(self, client) -> None:
        """Test that get result not found."""
        resp = client.get(f"/evaluate/results/{uuid.uuid4()}")
        assert resp.status_code == 404
