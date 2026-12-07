from fastapi import HTTPException, Request
from datetime import datetime, timezone
import os
import tempfile
from pathlib import Path

from src.features.md_ingestor.core.ingestor import DocIngestor
from src.features.md_ingestor.schemas.schemas import InputData, OutputData
from src.shared.schema.documents import DocumentToProcess, DocumentToDelete
from src.shared.connectors.neo4j.manager import Neo4jDBManager
from src.shared.connectors.postgres.base import PostgresManager
from src.shared.connectors.s3.manager import S3DBManager
from src.shared.microservices.base import Microservice
from src.shared.microservices.schemas import TaskSubmission
from src.shared.models.manager import ModelManager
from src.shared.logging.logger import DebugLogger
from src.features.rag.knowledge.retrieval.vector_retrieval import (
    VectorKnowledgeRetrieval,
)
from src.shared.realtime import emit_document_progress
from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()

DATE_FORMAT = settings.DATE_FORMAT


class MdIngestor(Microservice[InputData, OutputData]):
    def __init__(self):
        """Initialize the MdIngestor instance."""
        super().__init__(input_model=InputData, output_model=OutputData)

        self.logger = DebugLogger(
            class_name=self.__class__.__name__, main_feature="DOC", user="system"
        )

        self.logger.info("Initializing DocIngestor...")
        try:
            # Initialize database managers if not provided
            self.logger.info("Initializing databases...")
            self.db_manager = PostgresManager()
            self.db_manager.initialize()
            self.db_manager_neo4j = Neo4jDBManager()
            self.db_manager_s3 = S3DBManager()
            self.logger.success("Databases ready.")

            # Initialize RAG systems if not provided
            self.logger.info("Initializing Knowledge...")
            self.vector_retrieval = VectorKnowledgeRetrieval(
                db_manager=self.db_manager_neo4j
            )
            self.vector_manager = self.vector_retrieval.knowledge_manager
            self.vector_manager.load_index()
            self.logger.success("Knowledge ready.")

            # Initialize document ingestor
            self.logger.info("Initializing model manager...")
            self.model_manager = ModelManager()
            self.logger.success("Model manager ready.")

            # Initialize document ingestor
            self.logger.info("Initializing ingestor pipeline...")
            self.doc_ingestor = DocIngestor(
                model_manager=self.model_manager,
                vector_manager=self.vector_manager,
                db_manager_neo4j=self.db_manager_neo4j,
                db_manager=self.db_manager,
                db_manager_s3=self.db_manager_s3,
            )

            self.logger.info("Initializing custom routes...")
            self._register_legacy_routes()
            self._register_temporal_workers()

            self.logger.success(f"{self.__class__.__name__} initiated.")
        except Exception:
            self.logger.error("Error initializing DocIngestor.", exc_info=True)
            raise

    def _register_temporal_workers(self) -> None:
        """Register ingestion and deletion activities on this service process."""
        from temporalio import activity

        @activity.defn(name="ingest_document_activity")
        async def ingest_documents(payload: dict) -> dict:
            task_info = activity.info()
            task_id = f"{task_info.workflow_id}:{task_info.activity_id}"
            input_data = InputData.model_validate(
                {
                    "docs_to_ingest": payload.get("docs_to_ingest", []),
                    "socket_id": payload.get("socket_id"),
                }
            )
            result = await self._execute_ingestion(
                input_data, payload.get("user", "system"), task_id
            )
            return result.model_dump(mode="json")

        @activity.defn(name="delete_document_activity")
        async def delete_documents(payload: dict) -> dict:
            task_info = activity.info()
            task_id = f"{task_info.workflow_id}:{task_info.activity_id}"
            input_data = InputData.model_validate(
                {"docs_to_delete": payload.get("docs_to_delete", [])}
            )
            async with self.temporal_activity_heartbeat(task_id):
                result = await self.batch_delete_documents(
                    input_data=input_data,
                    user=payload.get("user", "system"),
                    task_id=task_id,
                )
            return result.model_dump(mode="json")

        self.register_temporal_worker(
            task_queue="ask-md-ingestor",
            activities=[ingest_documents, delete_documents],
            max_concurrent_activities=int(
                os.getenv("MD_INGESTOR_MAX_CONCURRENT_ACTIVITIES", "1")
            ),
        )

    def _register_internal_routes(self) -> None:
        """Expose sync service adapters only to versioned Temporal workflows."""

        async def ingest_internal(request: Request, body: InputData) -> OutputData:
            user, task_id = self.authenticate_temporal_activity(request)
            return await self._execute_ingestion(body, user, task_id)

        async def delete_internal(request: Request, body: InputData) -> OutputData:
            user, task_id = self.authenticate_temporal_activity(request)
            async with self.temporal_activity_heartbeat(task_id):
                return await self.batch_delete_documents(body, user, task_id)

        self.app.add_api_route(
            "/internal/execute",
            ingest_internal,
            methods=["POST"],
            response_model=OutputData,
            name="Temporal document ingestion",
        )
        self.app.add_api_route(
            "/internal/execute/batch_delete",
            delete_internal,
            methods=["POST"],
            response_model=OutputData,
            name="Temporal document deletion",
        )

    def _register_legacy_routes(self) -> None:
        """Retain old activity URLs as synchronous Temporal-only adapters."""
        self.register_legacy_task_status_route()

        async def ingest_compatibility(request: Request, body: InputData):
            async def process(input_data, user, task_id):
                return await self._execute_ingestion(input_data, user, task_id)

            return await self.run_legacy_temporal_task(
                request, body, process, "document ingestion"
            )

        async def delete_compatibility(request: Request, body: InputData):
            async def process(input_data, user, task_id):
                return await self.batch_delete_documents(input_data, user, task_id)

            return await self.run_legacy_temporal_task(
                request, body, process, "batch deletion"
            )

        self.app.add_api_route(
            "/execute",
            ingest_compatibility,
            methods=["POST"],
            response_model=TaskSubmission,
            status_code=202,
            name="Legacy Temporal ingestion adapter",
        )
        self.app.add_api_route(
            "/execute/batch_delete",
            delete_compatibility,
            methods=["POST"],
            response_model=TaskSubmission,
            status_code=202,
            name="Legacy Temporal deletion adapter",
        )

    async def _execute_ingestion(
        self, input_data: InputData, user: str, task_id: str
    ) -> OutputData:
        """Restore S3-backed markdown pages before executing the activity."""
        self.logger.set_user(user)
        self.db_manager_s3.config_log(user)
        with tempfile.TemporaryDirectory(prefix="askme-temporal-ingest-") as directory:
            documents = []
            for document_index, document in enumerate(input_data.docs_to_ingest or []):
                pages = []
                for page_index, page in enumerate(document.markdown_pages):
                    page_path = Path(page.filepath) if page.filepath else None
                    if page_path is None or not page_path.is_file():
                        if not page.s3_page:
                            raise FileNotFoundError(
                                f"Markdown page for '{document.og_filename}' is not durable."
                            )
                        content = self.db_manager_s3.get_markdown_page(
                            document.s3_bucket,
                            document.s3_path,
                            document.filename,
                            page.s3_page,
                        )
                        page_path = (
                            Path(directory)
                            / f"{document_index}_{page_index}_{Path(page.s3_page).name}"
                        )
                        page_path.write_bytes(content)
                        page = page.model_copy(update={"filepath": str(page_path)})
                    pages.append(page)
                documents.append(document.model_copy(update={"markdown_pages": pages}))

            restored_input = input_data.model_copy(update={"docs_to_ingest": documents})
            async with self.temporal_activity_heartbeat(task_id):
                return await self.process_request(restored_input, user, task_id)

    async def batch_delete_documents(
        self, input_data: InputData, user: str, task_id: str
    ) -> OutputData:
        """
        This is the core logic invoked by the durable Temporal activity.
        """
        self.logger.set_user(user)
        self.logger.info(
            f"Starting execution of task '{task_id}' requested by user '{user}'."
        )
        start_time = datetime.now()

        docs = input_data.docs_to_delete

        if not docs:
            self.logger.warning("Batch delete called but no documents were provided.")
            raise HTTPException(
                status_code=400, detail="No documents provided in 'docs_to_delete'."
            )

        docs = [
            DocumentToDelete(
                filename=d.filename,
                s3_bucket=d.s3_bucket,
                s3_path=d.s3_path,
                og_filename=d.og_filename,
                source_filepath=d.source_filepath,
            )
            if isinstance(d, DocumentToProcess)
            else d
            for d in docs
        ]

        self.logger.info(
            f"Received batch delete request for {len(docs)} files by user '{user}'."
        )

        results = await self.doc_ingestor.delete_documents_from_kb(docs)

        self.logger.success(f"Batch delete for {len(docs)} files completed.")

        return OutputData(
            docs_succeeded=[f for f in results["deleted"]],
            docs_failed=[f for f in results["failed"]],
            processing_time=(datetime.now() - start_time).total_seconds(),
            timestamp=datetime.now(timezone.utc).strftime(DATE_FORMAT),
        )

    async def process_request(
        self, input_data: InputData, user: str, task_id: str
    ) -> OutputData:
        """
        This is the core logic that runs in the BackgroundTask.
        """
        self.logger.info(
            f"Starting execution of task '{task_id}' requested by user '{user}'."
        )
        start_time = datetime.now()

        docs_to_ingest = input_data.docs_to_ingest
        docs_success_list = []
        docs_failed_list = []
        docs_cancelled_list = []

        if not docs_to_ingest:
            self.logger.error("No documents to ingest.")
        else:
            ingest_results = await self.doc_ingestor.ingest_batch(
                docs_to_ingest=docs_to_ingest,
                progress_callback=lambda stage, doc, **details: emit_document_progress(
                    input_data.socket_id,
                    stage=stage,
                    filename=doc.og_filename,
                    source_id=doc.knowledge_source_id,
                    **details,
                ),
            )
            for result in ingest_results:
                file = result.get("file")
                response_obj = result.get("response")
                if response_obj.status_code == 200:
                    docs_success_list.append(file)
                elif response_obj.status_code == 409 and result.get("cancelled"):
                    docs_cancelled_list.append(file)
                else:
                    docs_failed_list.append(file)

            # Clean up failed documents
            if docs_failed_list:
                self.logger.info(
                    f"Cleaning up {len(docs_failed_list)} failed documents from databases..."
                )
                await self.doc_ingestor.delete_documents_from_kb(docs_failed_list)

            if docs_success_list:
                self.logger.info("Cleaning up ingested documents leftovers...")
                for d in docs_success_list:
                    if d.source_filepath and d.source_filepath.exists():
                        os.remove(d.source_filepath)

        return OutputData(
            docs_succeeded=[f.og_filename for f in docs_success_list],
            docs_failed=[f.og_filename for f in docs_failed_list],
            docs_cancelled=[f.og_filename for f in docs_cancelled_list],
            processing_time=(datetime.now() - start_time).total_seconds(),
            timestamp=datetime.now(timezone.utc).strftime(DATE_FORMAT),
        )


microservice = MdIngestor()
app = microservice.app
