from __future__ import annotations

import json
import logging
from typing import Any

_logger = logging.getLogger("askme.audit")


def audit_event(
    event: str,
    *,
    actor: str,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    outcome: str = "success",
    details: dict[str, Any] | None = None,
) -> None:
    """Emit a structured, non-content audit event for centralized log retention."""
    record = {
        "event": event,
        "actor": actor,
        "action": action,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "outcome": outcome,
        "details": details or {},
    }
    _logger.info("audit_event %s", json.dumps(record, sort_keys=True, separators=(",", ":")))
