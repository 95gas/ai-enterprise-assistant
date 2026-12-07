"""Golden-set evaluation of chat tool selection (router precision and recall)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import yaml
from config.settings import CONFIG_DIR, REPOSITORY_ROOT
from pydantic import BaseModel, Field
from src.features.rag.chat.agents.deps import OrchestratorInput
from src.shared.models.messages import ChatMessage, MessageRole

_ASSEMBLED_DATASET_PATH = (
    CONFIG_DIR / "services" / "evaluation" / "datasets" / "tool_selection.yaml"
)
DATASET_PATH = (
    _ASSEMBLED_DATASET_PATH
    if _ASSEMBLED_DATASET_PATH.is_file()
    else REPOSITORY_ROOT
    / "services"
    / "evaluation"
    / "config"
    / "datasets"
    / "tool_selection.yaml"
)


class ToolSelectionSample(BaseModel):
    id: str
    question: str
    expected_actions: list[str] = Field(default_factory=list)
    available_actions: list[str] | None = None
    history: list[dict[str, str]] = Field(default_factory=list)


class Planner(Protocol):
    async def plan(self, query: str, request: Any, deps: Any) -> Any: ...


def load_tool_selection_dataset(path: Path | str = DATASET_PATH) -> list[ToolSelectionSample]:
    """Load the golden tool-selection dataset from YAML."""
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return [ToolSelectionSample(**sample) for sample in payload.get("samples", [])]


def score_actions(expected: Sequence[str], predicted: Sequence[str]) -> dict[str, float]:
    """Compute precision, recall and F1 for one routing decision."""
    expected_set, predicted_set = set(expected), set(predicted)
    true_positive = len(expected_set & predicted_set)
    precision = true_positive / len(predicted_set) if predicted_set else float(not expected_set)
    recall = true_positive / len(expected_set) if expected_set else float(not predicted_set)
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else float(precision == 1.0 and recall == 1.0)
    )
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "true_positive": float(true_positive),
        "false_positive": float(len(predicted_set - expected_set)),
        "false_negative": float(len(expected_set - predicted_set)),
    }


def summarize_scores(scores: Sequence[dict[str, float]]) -> dict[str, float]:
    """Average per-sample scores into a macro summary."""
    if not scores:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0, "accuracy": 0.0}
    keys = ("precision", "recall", "f1")
    summary = {key: sum(score[key] for score in scores) / len(scores) for key in keys}
    summary["accuracy"] = sum(score["f1"] == 1.0 for score in scores) / len(scores)
    return summary


def _sample_deps(available: Sequence[str]) -> Any:
    """Build minimal deps whose tool presence matches the sample's availability."""
    return type(
        "EvaluationDeps",
        (),
        {
            "doc_search": object() if "document_search" in available else None,
            "web_search": object() if "web_search" in available else None,
            "workspace_mcp": object() if "workspace" in available else None,
            "agent_factory": None,
        },
    )()


async def evaluate_planner(
    planner: Planner, samples: Sequence[ToolSelectionSample] | None = None
) -> list[dict[str, Any]]:
    """Run the planner over the golden set and score every decision."""
    samples = samples if samples is not None else load_tool_selection_dataset()
    results = []
    for sample in samples:
        available = sample.available_actions
        deps = _sample_deps(available) if available is not None else None
        history = [
            ChatMessage(
                role=MessageRole.USER if item["role"] == "user" else MessageRole.ASSISTANT,
                content=item["content"],
            )
            for item in sample.history
        ]
        request = OrchestratorInput(query=sample.question, history=history)
        plan = await planner.plan(sample.question, request, deps)
        predicted = list(plan.actions)
        results.append(
            {
                "id": sample.id,
                "question": sample.question,
                "expected": list(sample.expected_actions),
                "predicted": predicted,
                **score_actions(sample.expected_actions, predicted),
            }
        )
    return results
