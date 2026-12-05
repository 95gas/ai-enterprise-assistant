"""Run the golden tool-selection dataset against the live IntentPlanner.

Usage (in the compatibility gateway/chat environment):
    uv run python scripts/evaluate_tool_selection.py \
        --output data/eval_results/tool_selection_latest.json
"""

import argparse
import asyncio
import json
from pathlib import Path

import yaml
from config.settings import SettingsManager
from src.features.evaluation.tool_selection import (
    evaluate_planner,
    load_tool_selection_dataset,
    summarize_scores,
)
from src.features.rag.chat.agents.planner import IntentPlanner
from src.features.rag.chat.shared.agent_runtime.llm_factory import AgentFactory
from src.shared.models.manager import ModelManager

settings = SettingsManager.get_instance().get_settings()


def main() -> None:
    """Evaluate routing accuracy and optionally persist the full report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=None, help="Path to a tool-selection YAML.")
    parser.add_argument("--output", default=None, help="Where to write the JSON report.")
    args = parser.parse_args()

    samples = load_tool_selection_dataset(args.dataset) if args.dataset else load_tool_selection_dataset()
    config = settings.llm_intent
    provider = config.provider
    if not provider:
        raise SystemExit("llm_intent must configure a provider.")
    model_manager = ModelManager()
    llm = model_manager.get_model_from_config(config)
    factory = AgentFactory(llm=llm, provider=provider)
    planner = IntentPlanner(factory)

    results = asyncio.run(evaluate_planner(planner, samples))
    summary = summarize_scores(results)
    report = {"summary": summary, "samples": results}

    print(json.dumps(summary, indent=2))
    for result in results:
        if result["f1"] != 1.0:
            print(
                f"MISS {result['id']}: expected={result['expected']} "
                f"predicted={result['predicted']}"
            )
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            yaml.safe_dump(report, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        print(f"Report written to {output_path}")


if __name__ == "__main__":
    main()
