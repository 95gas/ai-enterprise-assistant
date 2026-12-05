import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from src.clients.auth import require_user
from src.features.rag.knowledge.api.authorization import (
    require_opa_permission,
    require_upload_permission,
)
from src.features.rag.knowledge.api.common import (
    DATE_FORMAT,
    FAST_SUPPORTED_MIMES,
    MAX_PRIVATE_DOCS_PER_USER,
    convert_paths,
    file_manager,
    logger,
    sanitize_name,
)
from src.features.rag.knowledge.api.dependencies import get_knowledge_agent
from src.features.temporal.config import temporal_enabled
from src.shared.realtime import emit_document_progress
from src.shared.connectors.s3.manager import S3DBManager
from src.shared.schema.documents import DocumentToProcess, ProcessingConfig
from src.shared.document_cancellation import (
    clear_document_processing,
    register_document_processing,
    request_document_cancellation,
)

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
        s3_manager = main_agent.get_s3_connection()
        s3_manager.config_log(user.email)
        docs_to_process = []
        docs_not_processed = {}
        seen_filenames = set()
        private_uploads = 0
        private_index = 0
        while f"file_{private_index}" in form:
            if form.get(f"s3_bucket_{private_index}", "shared") == "users":
                private_uploads += 1
            private_index += 1

        if private_uploads > MAX_PRIVATE_DOCS_PER_USER:
            raise HTTPException(
                status_code=400,
                detail=f"A user may have at most {MAX_PRIVATE_DOCS_PER_USER} private documents.",
            )
        if private_uploads:
            existing_private_docs = db_manager_neo4j.get_private_docs(user.email)
            if len(existing_private_docs) + private_uploads > MAX_PRIVATE_DOCS_PER_USER:
                raise HTTPException(
                    status_code=400,
                    detail=f"A user may have at most {MAX_PRIVATE_DOCS_PER_USER} private documents.",
                )

        i = 0
        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            while f"file_{i}" in form:
                upload_file = form[f"file_{i}"]
                filename = sanitize_name(upload_file.filename)
                s3_bucket = form.get(f"s3_bucket_{i}", "shared")
                s3_path = form.get(f"s3_path_{i}", "Common")
                method = form.get(f"method_{i}", "full")
                if s3_bucket not in {"users", "shared", "system"}:
                    raise HTTPException(status_code=400, detail="Invalid document bucket.")

                await require_upload_permission(
                    user, s3_bucket, f"{s3_bucket}/{s3_path}/{filename}"
                )
                if s3_bucket == "users":
                    s3_path = "Private"

                if filename in seen_filenames:
                    docs_not_processed[upload_file.filename] = "File duplicated."
                    i += 1
                    continue
                seen_filenames.add(filename)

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
                s3_manager.upload_original(
                    filename=filename,
                    content=file_content,
                    s3_bucket=s3_bucket,
                    s3_path=s3_path,
                    content_type=upload_file.content_type or "application/octet-stream",
                )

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
                        method=method,
                        tables=str(form.get(f"tables_{i}", "true")).lower()
                        == "true",
                        images=str(form.get(f"images_{i}", "true")).lower()
                        == "true",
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

            serialized = [convert_paths(doc.model_dump()) for doc in docs_to_process]
            registered_source_ids = []
            try:
                for doc in docs_to_process:
                    register_document_processing(
                        doc.knowledge_source_id, user.email
                    )
                    registered_source_ids.append(doc.knowledge_source_id)
                    emit_document_progress(
                        socket_id,
                        stage="queued",
                        filename=doc.og_filename,
                        source_id=doc.knowledge_source_id,
                    )

                result = await temporal_client.execute_document_ingestion(
                    docs_to_process=serialized,
                    user=user.email,
                    socket_id=socket_id,
                )
            finally:
                for source_id in registered_source_ids:
                    clear_document_processing(source_id)
            result["skipped"] = docs_not_processed
            return {"message": "Files processed via Temporal.", "data": result}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Processing error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/general/v0/docs/process/{source_id}/cancel", status_code=202)
async def cancel_document_processing(
    source_id: str,
    user=Depends(require_user),
):
    """Request cancellation of one document owned by the current user."""
    try:
        await require_opa_permission(user, "document:upload_common")
    except HTTPException as common_error:
        if common_error.status_code != 403:
            raise
        await require_opa_permission(user, "document:upload_private")

    result = request_document_cancellation(source_id, user.email)
    if result is None:
        raise HTTPException(status_code=404, detail="Document processing was not found.")
    if not result:
        raise HTTPException(
            status_code=409, detail="Document processing has already finished."
        )
    return {"status": "cancellation_requested"}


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
        s3_manager = S3DBManager()
        for doc in docs:
            await require_upload_permission(
                user,
                doc.get("s3_bucket", "shared"),
                "/".join(
                    part
                    for part in (
                        doc.get("s3_bucket", "shared"),
                        doc.get("s3_path", ""),
                        doc.get("filename", ""),
                    )
                    if part
                ),
            )
            source_value = doc.get("source_filepath")
            source_path = Path(source_value) if source_value else None
            if source_path is not None and source_path.is_file():
                s3_manager.upload_original(
                    filename=doc["filename"],
                    content=source_path.read_bytes(),
                    s3_bucket=doc.get("s3_bucket", "shared"),
                    s3_path=doc.get("s3_path", ""),
                    content_type=doc.get("content_type") or "application/octet-stream",
                )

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
