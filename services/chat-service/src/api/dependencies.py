from fastapi import Request


def get_chat_agent(request: Request):
    """Return the chat agent initialized by the application lifespan."""
    return request.app.state.main_agent


def get_pii_redactor(request: Request):
    """Return the PII redactor initialized by the application lifespan."""
    return request.app.state.pii_redactor


def get_nemo_guardrails(request: Request):
    """Return the NeMo guardrails service initialized by the application lifespan."""
    return request.app.state.nemo_guardrails
