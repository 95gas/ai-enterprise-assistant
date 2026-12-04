from fastapi import Request


def get_knowledge_agent(request: Request):
    """Return the knowledge agent initialized by the application lifespan."""
    return request.app.state.main_agent
