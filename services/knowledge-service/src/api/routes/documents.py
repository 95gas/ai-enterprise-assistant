from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from src.clients.auth import require_user
from src.features.rag.knowledge.api.authorization import require_opa_permission
from src.features.rag.knowledge.api.common import logger
from src.features.rag.knowledge.api.dependencies import get_knowledge_agent

router = APIRouter()


@router.get("/general/v0/docs")
async def list_documents(
    user=Depends(require_user),
    main_agent=Depends(get_knowledge_agent),
):
    """Retrieve all document records accessible by the user."""
    try:
        db_manager_neo4j = main_agent.get_neo4j_connection()
        db_manager_neo4j.config_log(user.email)
        return db_manager_neo4j.retrieve_documents(visibility_groups=user.groups)
    except Exception as e:
        logger.error(f"Error retrieving docs: {e}")
        raise HTTPException(
            status_code=500, detail="Could not retrieve document records."
        )


@router.get("/general/v0/docs/{s3_bucket}/{s3_path:path}/{filename}")
async def get_document_pages(
    s3_bucket: str,
    s3_path: str,
    filename: str,
    s3_page: str | None = None,
    user=Depends(require_user),
    main_agent=Depends(get_knowledge_agent),
):
    """Retrieve Markdown pages for a specific document."""
    try:
        db_manager_neo4j = main_agent.get_neo4j_connection()
        db_manager_neo4j.config_log(user.email)
        document = db_manager_neo4j.get_document_metadata(
            s3_bucket=s3_bucket, s3_path=s3_path, filename=filename
        )
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        await require_opa_permission(
            user,
            "document:read",
            resource={
                "document_id": f"{s3_bucket}/{s3_path}/{filename}",
                "visibility_groups": document.get("visibility_groups") or [],
                "uploaded_by": document.get("uploaded_by") or "",
            },
        )

        s3_manager = main_agent.get_s3_connection()
        s3_manager.config_log(user.email)

        if s3_page is None:
            pages = s3_manager.get_markdowns(
                s3_bucket=s3_bucket, s3_path=s3_path, filename=filename
            )
            pages_refs = {}
            for page_s3_path in pages:
                page_name = page_s3_path.key.split("_page")[-1].replace(".md", "")
                pages_refs[page_name] = page_s3_path.key.split("/markdown/")[-1]
            return pages_refs

        page_binary = s3_manager.get_markdown_page(
            s3_bucket=s3_bucket,
            s3_path=s3_path,
            filename=filename,
            s3_page=s3_page,
        )
        return PlainTextResponse(
            content=page_binary.decode("utf-8"),
            media_type="text/markdown",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving pages: {e}")
        raise HTTPException(status_code=404, detail="Pages not found.")


@router.delete("/general/v0/docs/{s3_bucket}/{s3_path:path}/{filename}")
async def delete_document(
    s3_bucket: str,
    s3_path: str,
    filename: str,
    user=Depends(require_user),
    main_agent=Depends(get_knowledge_agent),
):
    """Delete a file from storage and its associated data from Neo4j."""
    try:
        if "/markdown/" in s3_path:
            raise HTTPException(
                status_code=400, detail="s3_path cannot contain '/markdown/'."
            )

        db_manager_neo4j = main_agent.get_neo4j_connection()
        db_manager_neo4j.config_log(user.email)
        document = db_manager_neo4j.get_document_metadata(
            s3_bucket=s3_bucket, s3_path=s3_path, filename=filename
        )
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        await require_opa_permission(
            user,
            "document:delete",
            resource={
                "document_id": f"{s3_bucket}/{s3_path}/{filename}",
                "visibility_groups": document.get("visibility_groups") or [],
                "uploaded_by": document.get("uploaded_by") or "",
            },
        )

        s3_manager = main_agent.get_s3_connection()
        s3_manager.config_log(user.email)

        try:
            s3_manager.delete_markdowns(
                s3_bucket=s3_bucket, s3_path=s3_path, filename=filename
            )
        except FileNotFoundError:
            logger.warning("File not found in S3, may already be deleted.")

        db_manager_neo4j.delete_document(
            s3_bucket=s3_bucket, s3_path=s3_path, filename=filename
        )
        return {"message": f"Successfully deleted '{s3_path}/{filename}'."}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting document: {e}")
        raise HTTPException(status_code=500, detail="Error deleting file.")


@router.get("/general/v0/docs/buckets")
async def get_buckets(
    user=Depends(require_user),
    main_agent=Depends(get_knowledge_agent),
):
    """Retrieve all available S3 buckets."""
    try:
        s3_manager = main_agent.get_s3_connection()
        s3_manager.config_log(user.email)
        return s3_manager.get_folders()
    except Exception as e:
        logger.error(f"Error retrieving buckets: {e}")
        raise HTTPException(status_code=500, detail="Could not retrieve buckets.")
