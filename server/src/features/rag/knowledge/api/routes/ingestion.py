import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from src.features.authentication.client import require_user
from src.features.rag.knowledge.api.authorization import require_upload_permission
from src.features.rag.knowledge.api.common import (
    DATE_FORMAT,
    FAST_SUPPORTED_MIMES,
    convert_paths,
    file_manager,
    logger,
    sanitize_name,
)
from src.features.rag.knowledge.api.dependencies import get_knowledge_agent
from src.features.temporal.config import temporal_enabled
from src.shared.realtime import emit_document_progress
from src.shared.schema.documents import DocumentToProcess, ProcessingConfig

router = APIRouter()


@router.post("/general/v0/docs/process")
async def process_files(
    request: Request,
    user=Depends(require_user),
    main_agent=Depends(get_knowledge_agent),
):
    """
    Upload and process documents through the extraction-to-ingestion pipeline.

    Accepts multipart/form-data with file_0, file_1, ... and metadata fields.
    """
    try:
        form = await request.form()
        socket_id = form.get("socket_id")
        if not any(key.startswith("file_") for key in form):
            raise HTTPException(status_code=400, detail="No files provided.")

        main_agent.initialize(user=user.email)
        db_manager_neo4j = main_agent.get_neo4j_connection()
        docs_to_process = []
        docs_not_processed = {}
        i = 0
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            while f"file_{i}" in form:
                upload_file = form[f"file_{i}"]
                filename = sanitize_name(upload_file.filename)
                s3_bucket = form.get(f"s3_bucket_{i}", "shared")
                s3_path = form.get(f"s3_path_{i}", "Common")
                method = form.get(f"method_{i}", "full")

                await require_upload_permission(user, s3_bucket)
                if s3_bucket == "users":
                    s3_path = "Private"

                if db_manager_neo4j.check_duplicate_doc(
                    s3_bucket=s3_bucket, s3_path=s3_path, filename=filename
                ):
                    docs_not_processed[upload_file.filename] = "File already stored."
                    i += 1
                    continue

                if not file_manager.allowed_file(filename):
                    docs_not_processed[upload_file.filename] = "File type not allowed."
                    i += 1
                    continue

                file_content = await upload_file.read()
                tmp_file = tmp_path / filename
                with open(tmp_file, "wb") as file:
                    file.write(file_content)

                visibility_groups_str = form.get(f"visibility_groups_{i}", "")
                visibility_groups = (
                    [
                        group.strip()
                        for group in visibility_groups_str.split(",")
                        if group.strip()
                        and group.strip().lower() != user.email.lower()
                    ]
                    if s3_bucket != "users"
                    else [user.email]
                )

                doc = DocumentToProcess(
                    filename=filename,
                    visibility_groups=visibility_groups,
                    processing=ProcessingConfig(
                        method=method, tables=True, images=True
                    ),
                    content_type=upload_file.content_type,
                    s3_bucket=s3_bucket,
                    s3_path=s3_path,
                    uploaded_by=user.email,
                    og_last_modified=datetime.now(timezone.utc).strftime(DATE_FORMAT),
                    og_filename=upload_file.filename,
                    og_uri=None,
                    source_filepath=tmp_file,
                )
                docs_to_process.append(doc)
                i += 1

            unsupported_fast_docs = {
                doc.og_filename
                for doc in docs_to_process
                if doc.processing.method == "fast"
                and doc.content_type not in FAST_SUPPORTED_MIMES
            }
            if unsupported_fast_docs:
                raise HTTPException(
                    status_code=400,
                    detail="Fast extraction does not support: "
                    + ", ".join(sorted(unsupported_fast_docs)),
                )

            if docs_not_processed and not docs_to_process:
                return JSONResponse(
                    status_code=400,
                    content={
                        "message": "No files could be processed.",
                        "data": docs_not_processed,
                    },
                )

            temporal_client = request.app.state.temporal_client
            if not temporal_enabled() or temporal_client is None:
                raise HTTPException(
                    status_code=503,
                    detail="Temporal ingestion is unavailable. Enable Temporal and start its worker.",
                )

            for doc in docs_to_process:
                emit_document_progress(
                    socket_id,
                    stage="queued",
                    filename=doc.og_filename,
                    source_id=doc.knowledge_source_id,
                )

            serialized = [convert_paths(doc.model_dump()) for doc in docs_to_process]
            result = await temporal_client.execute_document_ingestion(
                docs_to_process=serialized,
                user=user.email,
                socket_id=socket_id,
            )
            result["skipped"] = docs_not_processed
            return {"message": "Files processed via Temporal.", "data": result}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Processing error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/orchestrate_ingestion")
async def orchestrate_ingestion(
    request: Request,
    user=Depends(require_user),
):
    """Trigger the end-to-end ingestion pipeline via Temporal."""
    try:
        form = await request.form()
        docs_str = form.get("docs_to_process")
        mode = form.get("mode", "full")

        if not docs_str:
            raise HTTPException(status_code=400, detail="Missing 'docs_to_process'.")

        docs = json.loads(docs_str)
        for doc in docs:
            await require_upload_permission(user, doc.get("s3_bucket", "shared"))

        temporal_client = request.app.state.temporal_client
        if temporal_enabled() and temporal_client:
            result = await temporal_client.execute_document_ingestion(
                docs_to_process=docs,
                user=user.email,
                mode=mode,
            )
            return {"status": "success", "data": result, "orchestrator": "temporal"}

        raise HTTPException(
            status_code=503,
            detail="Temporal ingestion is unavailable. Enable Temporal and start its worker.",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Orchestration error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
