"""
AskMe — Evaluation Storage Layer
==================================
Persists :class:`EvalRunResult` objects to either:

* **JSON files** (default, zero-dependency, good for local dev)
* **PostgreSQL** via the existing :class:`PostgresManager` pattern

The backend is selected by ``services/evaluation/config/evaluation.yaml → storage.backend``.
Both backends implement the same :class:`EvalStorage` abstract interface so
the benchmark runner and API are storage-agnostic.
"""

from __future__ import annotations

import json
import os
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from src.features.evaluation.schemas import EvalRunResult, EvalStatus
from src.shared.logging.logger import DebugLogger

_log = DebugLogger(class_name="EvalStorage", main_feature="EVALUATION")


# ---------------------------------------------------------------------------
# Abstract interface
# ---------------------------------------------------------------------------


class EvalStorage(ABC):
    """Persist and retrieve :class:`EvalRunResult` objects."""

    @abstractmethod
    async def save(self, result: EvalRunResult) -> None:
        """Upsert *result* by ``run_id``."""

    @abstractmethod
    async def get(self, run_id: str) -> Optional[EvalRunResult]:
        """Retrieve a single run by ID; None if not found."""

    @abstractmethod
    async def list_runs(
        self,
        limit: int = 50,
        backend: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[EvalRunResult]:
        """Return recent runs, optionally filtered."""


# ---------------------------------------------------------------------------
# JSON storage (default)
# ---------------------------------------------------------------------------


class JsonEvalStorage(EvalStorage):
    """
    Stores each run as a pretty-printed JSON file under *root_dir*.

    File naming: ``{root_dir}/{run_id}.json``
    """

    def __init__(self, root_dir: str = "data/eval_results") -> None:
        """Initialize the JsonEvalStorage instance."""
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)

    def _path(self, run_id: str) -> Path:
        """Return the storage path for an evaluation run."""
        return self._root / f"{run_id}.json"

    async def save(self, result: EvalRunResult) -> None:  # noqa: D401
        """Save the requested value."""
        path = self._path(result.run_id)
        path.write_text(
            result.model_dump_json(indent=2),
            encoding="utf-8",
        )
        _log.info(f"[Storage] Saved run {result.run_id} → {path}")

    async def get(self, run_id: str) -> Optional[EvalRunResult]:
        """Return the requested value."""
        path = self._path(run_id)
        if not path.exists():
            return None
        return EvalRunResult.model_validate_json(path.read_text(encoding="utf-8"))

    async def list_runs(
        self,
        limit: int = 50,
        backend: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[EvalRunResult]:
        """Return the stored evaluation runs."""
        files = sorted(
            self._root.glob("*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        results: List[EvalRunResult] = []
        for f in files:
            try:
                run = EvalRunResult.model_validate_json(f.read_text(encoding="utf-8"))
                if backend and run.backend != backend:
                    continue
                if status and run.status != status:
                    continue
                results.append(run)
                if len(results) >= limit:
                    break
            except Exception as exc:
                _log.warning(f"[Storage] Could not parse {f}: {exc}")
        return results


# ---------------------------------------------------------------------------
# PostgreSQL storage (optional)
# ---------------------------------------------------------------------------


class PostgresEvalStorage(EvalStorage):
    """
    Stores evaluation runs in a ``evaluation_runs`` table.

    The table is created automatically on first use via SQLAlchemy Core.
    Uses the existing :class:`PostgresManager` connection pool.
    """

    _TABLE_DDL = """
    CREATE TABLE IF NOT EXISTS evaluation_runs (
        run_id      TEXT PRIMARY KEY,
        backend     TEXT NOT NULL,
        dataset_name TEXT NOT NULL,
        model_name  TEXT NOT NULL,
        status      TEXT NOT NULL,
        started_at  TIMESTAMPTZ,
        finished_at TIMESTAMPTZ,
        payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at  TIMESTAMPTZ DEFAULT NOW()
    );
    """

    def __init__(self) -> None:
        """Initialize the PostgresEvalStorage instance."""
        from src.shared.connectors.postgres.base import get_postgres_manager

        self._pg = get_postgres_manager()
        self._ensure_table()

    def _ensure_table(self) -> None:
        """Ensure table."""
        from sqlalchemy import text

        with self._pg.session() as sess:
            sess.execute(text(self._TABLE_DDL))

    async def save(self, result: EvalRunResult) -> None:
        """Save the requested value."""
        from sqlalchemy import text
        import asyncio

        payload = json.loads(result.model_dump_json())

        def _upsert() -> None:
            """Insert or update an evaluation record."""
            with self._pg.session() as sess:
                sess.execute(
                    text("""
                        INSERT INTO evaluation_runs
                            (run_id, backend, dataset_name, model_name, status,
                             started_at, finished_at, payload)
                        VALUES
                            (:run_id, :backend, :dataset_name, :model_name, :status,
                             :started_at, :finished_at, :payload::jsonb)
                        ON CONFLICT (run_id) DO UPDATE SET
                            status      = EXCLUDED.status,
                            finished_at = EXCLUDED.finished_at,
                            payload     = EXCLUDED.payload
                    """),
                    {
                        "run_id": result.run_id,
                        "backend": str(result.backend),
                        "dataset_name": result.dataset_name,
                        "model_name": result.model_name,
                        "status": str(result.status),
                        "started_at": result.started_at,
                        "finished_at": result.finished_at,
                        "payload": json.dumps(payload),
                    },
                )

        await asyncio.to_thread(_upsert)
        _log.info(f"[PGStorage] Upserted run {result.run_id}")

    async def get(self, run_id: str) -> Optional[EvalRunResult]:
        """Return the requested value."""
        from sqlalchemy import text
        import asyncio

        def _select() -> Optional[dict]:
            """Select the requested value."""
            with self._pg.session() as sess:
                row = sess.execute(
                    text("SELECT payload FROM evaluation_runs WHERE run_id = :rid"),
                    {"rid": run_id},
                ).fetchone()
                return row[0] if row else None

        payload = await asyncio.to_thread(_select)
        if payload is None:
            return None
        return EvalRunResult.model_validate(payload)

    async def list_runs(
        self,
        limit: int = 50,
        backend: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[EvalRunResult]:
        """Return the stored evaluation runs."""
        from sqlalchemy import text
        import asyncio

        where_clauses = []
        params: dict = {"limit": limit}
        if backend:
            where_clauses.append("backend = :backend")
            params["backend"] = backend
        if status:
            where_clauses.append("status = :status")
            params["status"] = status

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        query = f"SELECT payload FROM evaluation_runs {where_sql} ORDER BY created_at DESC LIMIT :limit"

        def _query() -> List[dict]:
            """Execute a query against evaluation storage."""
            with self._pg.session() as sess:
                rows = sess.execute(text(query), params).fetchall()
                return [r[0] for r in rows]

        rows = await asyncio.to_thread(_query)
        return [EvalRunResult.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def get_eval_storage(
    backend: str = "json", json_dir: str = "data/eval_results"
) -> EvalStorage:
    """
    Return the configured storage backend.

    Parameters
    ----------
    backend:
        ``"json"`` or ``"postgres"``.
    json_dir:
        Root directory for JSON storage.
    """
    if backend == "postgres":
        return PostgresEvalStorage()
    return JsonEvalStorage(root_dir=json_dir)
