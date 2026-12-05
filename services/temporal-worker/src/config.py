import os


def temporal_enabled() -> bool:
    """Return whether Temporal integration is enabled."""
    return os.getenv("TEMPORAL_ENABLED", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }
