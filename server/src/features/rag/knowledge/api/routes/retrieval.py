import asyncio
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from src.features.authentication.client import require_user
from src.features.rag.knowledge.api.common import logger
from src.features.rag.knowledge.api.dependencies import get_knowledge_agent
from src.features.rag.knowledge.retrieval.retriever import CustomRetriever

router = APIRouter()


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8192)
    top_k: int = Field(default=10, ge=1, le=100)
    selected_documents: List[str] = Field(default_factory=list)
    selected_page_numbers: List[int] = Field(default_factory=list)
    selected_chunk_numbers: List[int] = Field(default_factory=list)


@router.post("/general/v0/retrieve")
async def retrieve_documents(
    body: RetrieveRequest,
    user=Depends(require_user),
    main_agent=Depends(get_knowledge_agent),
):
    """Search the knowledge base, restricted to the authenticated user's groups."""
    try:
        retriever = CustomRetriever(
            database_manager=main_agent.get_neo4j_connection(),
            similarity_top_k=body.top_k,
            user=user.email,
        )
        retriever.set_groups(user.groups or [])
        if body.selected_documents:
            retriever.set_selected_documents(body.selected_documents)
        if body.selected_page_numbers:
            retriever.set_selected_page_numbers(body.selected_page_numbers)
        if body.selected_chunk_numbers:
            retriever.set_selected_chunk_numbers(body.selected_chunk_numbers)

        nodes = await asyncio.to_thread(retriever.retrieve, body.query)
        return {
            "results": [
                {
                    "text": node.node.get_content(),
                    "score": node.score,
                    "metadata": jsonable_encoder(node.node.metadata),
                }
                for node in nodes
            ]
        }
    except Exception as e:
        logger.error(f"Error retrieving documents: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not retrieve documents.")
