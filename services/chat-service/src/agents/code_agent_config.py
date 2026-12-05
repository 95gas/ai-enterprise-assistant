import os


def require_code_agent_enabled() -> None:
    """Refuse CodeAgent execution unless it is explicitly enabled by deployment."""
    if os.getenv("SMOLAGENTS_CODE_AGENT_ENABLED", "false").strip().lower() not in {
        "1",
        "true",
        "yes",
    }:
        raise RuntimeError("The CodeAgent is disabled for this deployment.")
