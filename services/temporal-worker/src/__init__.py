from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from src.features.temporal.client import TemporalMicroserviceClient
    from src.features.temporal.worker import run_microservices_worker

__all__ = ["TemporalMicroserviceClient", "run_microservices_worker"]


def __getattr__(name: str) -> Any:
    """Load a Temporal module attribute on demand."""
    if name == "TemporalMicroserviceClient":
        from src.features.temporal.client import TemporalMicroserviceClient

        return TemporalMicroserviceClient
    if name == "run_microservices_worker":
        from src.features.temporal.worker import run_microservices_worker

        return run_microservices_worker
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
"""Service-local modules in the shared ``src`` namespace."""

from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)
