from fastapi import APIRouter

router = APIRouter()


@router.get("/healthcheck")
async def healthcheck():
    """Return the application health status."""
    return {"healthcheck": "CHAT SERVICE OK"}


@router.get("/")
async def root():
    """Return service information for the root endpoint."""
    return {"service": "chat-microservice", "status": "running"}
