import os


def is_code_agent_enabled() -> bool:
    """Return whether deployment configuration explicitly enables CodeAgent."""
    return os.getenv("SMOLAGENTS_CODE_AGENT_ENABLED", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def is_code_agent_web_search_enabled(user_search_allowed: bool) -> bool:
    """Honor user permissions and the deployment's CodeAgent search switch."""
    return user_search_allowed and os.getenv(
        "SMOLAGENTS_CODE_AGENT_WEB_SEARCH_ENABLED", "true"
    ).strip().lower() in {"1", "true", "yes"}


def require_code_agent_enabled() -> None:
    """Refuse CodeAgent execution unless it is explicitly enabled by deployment."""
    if not is_code_agent_enabled():
        raise RuntimeError("The CodeAgent is disabled for this deployment.")
