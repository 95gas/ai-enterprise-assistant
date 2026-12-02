"""
AskMe — Evaluation Dataset Loader
====================================
Loads :class:`EvalSample` lists from YAML files stored under
``config/evaluation/datasets/``.

Datasets are referenced by name in ``config/evaluation.yaml`` and in
API requests (``dataset_name`` field).  The loader also supports injecting
live answers from the RAG pipeline so the same golden-question set can be
used for both offline (ground-truth-only) and online (live-answer) evaluation.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

import yaml

from src.services.evaluation.schemas import EvalSample
from src.common.logging.logger import DebugLogger

_log = DebugLogger(class_name="DatasetLoader", main_feature="EVALUATION")
logger = logging.getLogger(__name__)

# Base directory (relative to the server package root)
_DATASET_BASE = (
    Path(__file__).parent.parent.parent.parent / "config" / "evaluation" / "datasets"
)


def load_dataset(path: str) -> List[EvalSample]:
    """
    Load a YAML evaluation dataset file and return :class:`EvalSample` list.

    The YAML file must have a top-level ``samples`` key whose items can
    contain: ``question``, ``ground_truth``, ``answer`` (optional pre-filled),
    ``contexts`` (optional pre-filled), ``metadata``.

    Parameters
    ----------
    path:
        Relative path from the repo root *or* absolute path to the YAML file.
    """
    resolved = Path(path)
    if not resolved.is_absolute():
        # Try relative to dataset base first, then repo root
        candidate = _DATASET_BASE / resolved.name
        if candidate.exists():
            resolved = candidate
        else:
            resolved = Path(__file__).parent.parent.parent.parent / path

    if not resolved.exists():
        raise FileNotFoundError(f"Dataset file not found: {resolved}")

    with resolved.open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)

    samples_raw: List[dict] = raw.get("samples", [])
    samples: List[EvalSample] = []
    for item in samples_raw:
        samples.append(
            EvalSample(
                question=item["question"],
                ground_truth=item.get("ground_truth"),
                answer=item.get("answer", ""),
                contexts=item.get("contexts", []),
                knowledge_source_ids=item.get("knowledge_source_ids", []),
                metadata=item.get("metadata", {}),
            )
        )

    _log.info(f"[Dataset] Loaded {len(samples)} samples from {resolved}")
    return samples


def load_dataset_by_name(
    dataset_name: str,
    eval_config: Optional[Dict] = None,
) -> List[EvalSample]:
    """
    Load a dataset by its logical name as defined in ``evaluation.yaml``.

    Parameters
    ----------
    dataset_name:
        Key under ``datasets:`` in ``config/evaluation.yaml``
        (e.g. ``"default"`` or ``"enterprise_qa"``).
    eval_config:
        Pre-parsed evaluation.yaml dict.  Loaded from disk if None.
    """
    if eval_config is None:
        cfg_path = (
            Path(__file__).parent.parent.parent.parent / "config" / "evaluation.yaml"
        )
        with cfg_path.open(encoding="utf-8") as fh:
            eval_config = yaml.safe_load(fh)

    datasets_cfg = eval_config.get("datasets", {})
    if dataset_name not in datasets_cfg:
        available = list(datasets_cfg.keys())
        raise ValueError(
            f"Dataset '{dataset_name}' not found in evaluation.yaml. "
            f"Available: {available}"
        )

    path = datasets_cfg[dataset_name]["path"]
    return load_dataset(path)
