import os
import docx
from pptx import Presentation
import fitz  # PyMuPDF
import pytesseract
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import List
from pathvalidate import sanitize_filepath
from pdf2image import convert_from_path
from fastapi import Request
from src.shared.logging.logger import DebugLogger
from src.shared.microservices.base import Microservice
from src.shared.microservices.schemas import TaskSubmission
from src.shared.schema.documents import (
    DocumentToDelete,
    DocumentToIngest,
    DocumentToProcess,
    MarkdownPage,
)
from src.domain.knowledge.provenance import default_provenance_tracker
from src.shared.realtime import emit_document_progress
from src.shared.document_cancellation import is_document_cancellation_requested
from src.shared.models.manager import ModelManager
from src.shared.connectors.postgres.base import PostgresManager
from src.shared.connectors.s3.manager import S3DBManager
from src.features.md_maker.core.partitioner import FilePartitioner
from src.features.md_maker.core.utils.language_detector import PdfLanguageDetector
from src.shared.document_processing.parser.table import TableHelper
from src.shared.document_processing.services.llm_service import LLMService
from src.shared.errors import FileProcessingError
from src.features.md_maker.schemas.schemas import InputData, OutputData
from src.shared.document_processing.utils.utils import convert_file_to_pdf
from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()

DATE_FORMAT = settings.DATE_FORMAT


class MdMaker(Microservice[InputData, OutputData]):
    """
    Microservice for Markdown Creation.
    Executes fast/full extraction as Temporal activities. Only Temporal-issued
    compatibility calls are accepted over HTTP; normal work is polled by the
    service-bound worker.
    """

    def __init__(self):
        """Initialize the MdMaker instance."""
        super().__init__(input_model=InputData, output_model=OutputData)

        self.logger = DebugLogger(
            class_name=self.__class__.__name__, main_feature="DOC", user="system"
        )

        self.logger.info("Initializing Text Extraction Engine...")
        self.db_manager = PostgresManager()
        self.db_manager.initialize()
        self.s3_manager = S3DBManager()
        self.model_manager = ModelManager()

        # Load Models
        self.main_llm = self.model_manager.get_model_from_config(settings.llm_doc)
        self.helper_vllm = self.model_manager.get_model_from_config(settings.llm_vision)

        # Load Services
        llm_doc_service = LLMService(db_manager=self.db_manager)
        table_manager = TableHelper(llm_doc_service=llm_doc_service)
        lang_detector = PdfLanguageDetector(
            vllm=self.main_llm, llm_doc_service=llm_doc_service
        )

        # Initialize Partitioner
        self.partition_engine = FilePartitioner(
            main_llm=self.main_llm,
            helper_llm=self.helper_vllm,
            lang_detector=lang_detector,
            table_manager=table_manager,
            llm_doc_service=llm_doc_service,
        )
        self.logger.success("Dependencies initialized.")
        self._register_legacy_routes()
        self._register_temporal_worker()

    def _cancelled_document(
        self, input_data: InputData, doc: DocumentToProcess
    ) -> None:
        """Emit a cancellation event for the document being processed."""
        emit_document_progress(
            input_data.socket_id,
            stage="cancelled",
            filename=doc.og_filename,
            source_id=doc.knowledge_source_id,
        )

    def _register_internal_routes(self) -> None:
        """Keep the synchronous compatibility route restricted to Temporal."""
        def route_for(mode: str):
            async def execute_internal(request: Request, body: InputData) -> OutputData:
                user, task_id = self.authenticate_temporal_activity(request)
                return await self._execute_extraction(
                    body, user, task_id, mode
                )

            return execute_internal

        for mode in ("fast", "full"):
            self.app.add_api_route(
                f"/internal/execute/{mode}",
                route_for(mode),
                methods=["POST"],
                response_model=OutputData,
                name=f"Temporal {mode} extraction",
            )

    def _register_legacy_routes(self) -> None:
        """Keep old Temporal activity URLs as synchronous, issuer-checked adapters."""
        self.register_legacy_task_status_route()

        def route_for(mode: str):
            async def execute_compatibility(request: Request, body: InputData):
                async def process(input_data, user, task_id):
                    return await self._execute_extraction(
                        input_data, user, task_id, mode
                    )

                return await self.run_legacy_temporal_task(
                    request, body, process, f"{mode} extraction"
                )

            return execute_compatibility

        for mode in ("fast", "full"):
            self.app.add_api_route(
                f"/execute/{mode}",
                route_for(mode),
                methods=["POST"],
                response_model=TaskSubmission,
                status_code=202,
                name=f"Legacy Temporal {mode} adapter",
            )

    async def _execute_extraction(
        self, input_data: InputData, user: str, task_id: str, mode: str
    ) -> OutputData:
        """Restore the durable source, extract it, and persist markdown in S3."""
        processor = (
            self.process_request_fast if mode == "fast" else self.process_request_full
        )
        self.logger.set_user(user)
        self.s3_manager.config_log(user)
        with tempfile.TemporaryDirectory(prefix="askme-temporal-extract-") as directory:
            docs_to_process = []
            for index, doc in enumerate(input_data.docs_to_process):
                source_path = doc.source_filepath
                if source_path is None or not source_path.is_file():
                    try:
                        content = self.s3_manager.get_original(
                            doc.s3_bucket, doc.s3_path, doc.filename
                        )
                    except Exception:
                        if not doc.og_filename or doc.og_filename == doc.filename:
                            raise
                        content = self.s3_manager.get_original(
                            doc.s3_bucket, doc.s3_path, doc.og_filename
                        )
                    source_path = Path(directory) / f"{index}_{Path(doc.filename).name}"
                    source_path.write_bytes(content)
                    doc = doc.model_copy(update={"source_filepath": source_path})
                docs_to_process.append(doc)

            restored_input = input_data.model_copy(
                update={"docs_to_process": docs_to_process}
            )
            async with self.temporal_activity_heartbeat(task_id):
                result: OutputData = await processor(restored_input, user, task_id)

            for document in result.docs_to_ingest:
                if document is None:
                    continue
                missing_pages = []
                for page in document.markdown_pages:
                    if page.s3_page and not page.filepath:
                        continue
                    if not page.filepath:
                        raise FileNotFoundError("Extracted markdown page path is missing.")
                    page_path = Path(page.filepath)
                    missing_pages.append(
                        (
                            page,
                            {
                                "page_name": page_path.name,
                                "page_content": page_path.read_text(encoding="utf-8"),
                                "metadata": {},
                            },
                        )
                    )
                if missing_pages:
                    uploaded_pages = self.s3_manager.upload_markdowns(
                        filename=document.filename,
                        markdowns=[payload for _, payload in missing_pages],
                        s3_bucket=document.s3_bucket,
                        s3_path=document.s3_path,
                    )
                    for (page, _), uploaded in zip(missing_pages, uploaded_pages):
                        page.s3_page = uploaded["metadata"]["s3_page"]

            for document in [*result.docs_to_ingest, *result.docs_to_delete]:
                if document is None:
                    continue
                for page in getattr(document, "markdown_pages", []):
                    if page.filepath:
                        Path(page.filepath).unlink(missing_ok=True)
                    page.filepath = None
                document.source_filepath = None
            return result

    def _register_temporal_worker(self) -> None:
        """Poll the extraction queue and execute work inside Temporal activities."""
        from temporalio import activity

        @activity.defn(name="extract_document_activity")
        async def extract_document(payload: dict) -> dict:
            mode = payload.get("mode", "full")
            if mode not in {"fast", "full"}:
                raise ValueError(f"Unsupported extraction mode: {mode}")
            task_info = activity.info()
            task_id = f"{task_info.workflow_id}:{task_info.activity_id}"
            result = await self._execute_extraction(
                InputData.model_validate(
                    {
                        "docs_to_process": payload.get("docs_to_process", []),
                        "socket_id": payload.get("socket_id"),
                    }
                ),
                payload.get("user", "system"),
                task_id,
                mode,
            )
            return result.model_dump(mode="json")

        self.register_temporal_worker(
            task_queue="ask-md-maker",
            activities=[extract_document],
            max_concurrent_activities=int(
                os.getenv("MD_MAKER_MAX_CONCURRENT_ACTIVITIES", "1")
            ),
        )

    async def process_request(
        self, input_data: InputData, user: str, task_id: str
    ) -> OutputData:
        """Process request."""
        raise NotImplementedError(
            "Use specific process_request_fast or process_request_full"
        )

    # =================================================================================================
    # --- LOGIC: FAST EXTRACTION ---
    # =================================================================================================
    async def process_request_fast(
        self, input_data: InputData, user: str, task_id: str
    ) -> OutputData:
        """Process request fast."""
        self.logger.info(
            f"Starting FAST execution of task '{task_id}' requested by user '{user}'."
        )
        start_time = datetime.now()
        docs_to_process = input_data.docs_to_process
        md_folder_output = Path(input_data.md_output_path)

        docs_success_list = []
        docs_failed_list = []
        docs_cancelled_list = []

        if not docs_to_process:
            self.logger.error("No documents to process.")

        for doc in docs_to_process:
            try:
                if is_document_cancellation_requested(doc.knowledge_source_id):
                    self._cancelled_document(input_data, doc)
                    docs_cancelled_list.append(doc.og_filename)
                    continue

                tmp_file = doc.source_filepath
                emit_document_progress(
                    input_data.socket_id,
                    stage="extracting",
                    filename=doc.og_filename,
                    source_id=doc.knowledge_source_id,
                )

                md_pages = await self._process_file_fast(tmp_file, doc.filename)
                if is_document_cancellation_requested(doc.knowledge_source_id):
                    self._cancelled_document(input_data, doc)
                    docs_cancelled_list.append(doc.og_filename)
                    continue

                output_path = md_folder_output / sanitize_filepath(
                    doc.filename.split(".")[0]
                )
                md_list = [md_pages[i]["page_content"] for i in range(len(md_pages))]

                pages_filepath = self._save_markdown_files(
                    output_path, md_list, doc.filename
                )
                if is_document_cancellation_requested(doc.knowledge_source_id):
                    for filepath in pages_filepath:
                        Path(filepath).unlink(missing_ok=True)
                    self._cancelled_document(input_data, doc)
                    docs_cancelled_list.append(doc.og_filename)
                    continue

                self.logger.success(f"Markdown created for file '{doc.filename}'.")

                default_provenance_tracker.advance_stage(
                    doc.knowledge_source_id, "converted_md"
                )
                emit_document_progress(
                    input_data.socket_id,
                    stage="converting",
                    filename=doc.og_filename,
                    source_id=doc.knowledge_source_id,
                )
                docs_success_list.append(
                    DocumentToIngest(
                        **doc.model_dump(),
                        markdown_pages=[
                            MarkdownPage(
                                filepath=fp, knowledge_source_id=doc.knowledge_source_id
                            )
                            for fp in pages_filepath
                        ],
                    )
                )
            except Exception as e:
                self.logger.error(f"Error processing file '{doc.filename}': {e}")
                emit_document_progress(
                    input_data.socket_id,
                    stage="failed",
                    filename=doc.og_filename,
                    source_id=doc.knowledge_source_id,
                    error="Document extraction failed.",
                )
                docs_failed_list.append(
                    DocumentToDelete(
                        filename=doc.filename,
                        s3_bucket=doc.s3_bucket,
                        s3_path=doc.s3_path,
                        og_filename=doc.og_filename,
                        source_filepath=doc.source_filepath,
                    )
                )

        return OutputData(
            docs_to_ingest=docs_success_list,
            docs_to_delete=docs_failed_list,
            docs_cancelled=docs_cancelled_list,
            processing_time=(datetime.now() - start_time).total_seconds(),
            timestamp=datetime.now(timezone.utc).strftime(DATE_FORMAT),
        )

    async def _process_file_fast(self, file_path: str, filename: str) -> List[dict]:
        """Process file fast."""
        self.logger.info(f"Starting fast text extraction pipeline for file: {filename}")

        ext = os.path.splitext(filename)[1].lower()

        legacy_office = [".doc", ".ppt"]
        excel_extensions = [".xlsx", ".xls"]

        try:
            # --- 1. EXCEL (Use Pandas via OfficeHelper) ---
            if ext in excel_extensions:
                self.logger.info(f"Using Excel Fast Processor for {filename}")
                return await self.partition_engine.office_processor.get_markdown_excel(
                    str(file_path), filename
                )

            # --- 2. MODERN OFFICE (.docx, .pptx) - DIRECT EXTRACTION ---
            elif ext == ".docx":
                self.logger.info(f"Using Direct DOCX Processor for {filename}")
                return await self._extract_text_docx(file_path, filename)

            elif ext == ".pptx":
                self.logger.info(f"Using Direct PPTX Processor for {filename}")
                return await self._extract_text_pptx(file_path, filename)

            # --- 3. LEGACY OFFICE (.doc, .ppt) - CONVERT TO PDF ---
            elif ext in legacy_office:
                self.logger.info(
                    f"Converting legacy file {filename} to PDF for extraction..."
                )
                with tempfile.TemporaryDirectory() as temp_dir:
                    convert_file_to_pdf(file_path, temp_dir)
                    pdf_files = [
                        f for f in os.listdir(temp_dir) if f.lower().endswith(".pdf")
                    ]
                    if not pdf_files:
                        raise FileProcessingError(
                            "PDF conversion failed: No PDF created",
                            filename,
                            "ConversionError",
                        )
                    temp_pdf_path = os.path.join(temp_dir, pdf_files[0])
                    return await self._extract_text_fast(temp_pdf_path, filename)

            # --- 4. PDF (Direct Extraction) ---
            elif ext == ".pdf":
                return await self._extract_text_fast(str(file_path), filename)

            else:
                raise FileProcessingError(
                    f"Unsupported file type for fast extraction: {ext}",
                    filename,
                    "ValidationError",
                )

        except Exception as e:
            self.logger.error(
                f"Fast text extraction error: {filename}. Error: {str(e)}",
                exc_info=True,
            )
            raise FileProcessingError(str(e), filename, "PartitioningError")

    @staticmethod
    async def _extract_text_docx(file_path: str, filename: str) -> List[dict]:
        """Extract text from DOCX directly using python-docx."""
        try:
            doc = docx.Document(file_path)
            # Combine paragraphs into one text block
            full_text = []
            for para in doc.paragraphs:
                if para.text.strip():
                    full_text.append(para.text)

            # Extract text from tables
            for table in doc.tables:
                for row in table.rows:
                    row_text = [cell.text for cell in row.cells]
                    full_text.append(" | ".join(row_text))

            content = "\n\n".join(full_text)
            return [
                {
                    "page_content": content,
                    "metadata": {"filename": filename, "page_number": 1},
                }
            ]
        except Exception as e:
            raise FileProcessingError(
                f"DOCX extraction failed: {str(e)}", filename, "ParsingError"
            )

    @staticmethod
    async def _extract_text_pptx(file_path: str, filename: str) -> List[dict]:
        """Extract text from PPTX directly using python-pptx."""
        try:
            prs = Presentation(file_path)
            slides_content = []

            for i, slide in enumerate(prs.slides):
                slide_text = []

                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text.strip():
                        slide_text.append(shape.text)

                if slide_text:
                    content = "\n".join(slide_text)
                    slides_content.append(
                        {
                            "page_content": content,
                            "metadata": {"filename": filename, "page_number": i + 1},
                        }
                    )

            if not slides_content:
                # Return at least one empty page if no text found
                return [
                    {
                        "page_content": "",
                        "metadata": {"filename": filename, "page_number": 1},
                    }
                ]

            return slides_content
        except Exception as e:
            raise FileProcessingError(
                f"PPTX extraction failed: {str(e)}", filename, "ParsingError"
            )

    async def _extract_text_fast(
        self, pdf_path: str, filename: str
    ) -> List[
        dict
    ]:  # {'page_content': str, 'metadata': {'filename': str, 'page_number': int}}
        """Extract text from a PDF efficiently, using OCR only if needed."""
        results = []
        ocr_needed = False

        # Step 1: Try direct extraction using PyMuPDF (fitz)
        try:
            with fitz.open(pdf_path) as doc:
                for index, page in enumerate(doc):
                    text = page.get_text("text")
                    if text.strip():
                        results.append(
                            {
                                "page_content": text,
                                "metadata": {
                                    "filename": filename,
                                    "page_number": index + 1,
                                },
                            }
                        )
                    else:
                        ocr_needed = True  # empty page found

                # If most pages have text, skip OCR and return direct results
                if not ocr_needed or (len(doc) > 0 and len(results) > (len(doc) * 0.8)):
                    return results
        except Exception as e:
            self.logger.warning(
                f"Direct extraction failed or incomplete for {filename}: {e}. Falling back to OCR."
            )

        # Step 2: OCR pipeline for image PDFs (fallback)
        self.logger.info(f"Performing OCR for {filename}...")
        ocr_results = []
        try:
            images = convert_from_path(pdf_path, dpi=300)
            with tempfile.TemporaryDirectory() as _temp_dir:
                for i, image in enumerate(images):
                    # OCR logic using Pytesseract
                    ocr_text = pytesseract.image_to_string(image)
                    ocr_results.append(
                        {
                            "page_content": ocr_text,
                            "metadata": {"filename": filename, "page_number": i + 1},
                        }
                    )
        except Exception as e:
            self.logger.error(f"OCR failed for {filename}: {e}")
            raise e

        return ocr_results

    # =================================================================================================
    # --- LOGIC: FULL EXTRACTION ---
    # =================================================================================================
    async def process_request_full(
        self, input_data: InputData, user: str, task_id: str
    ) -> OutputData:
        """Process request full."""
        self.logger.info(
            f"Starting FULL execution of task '{task_id}' requested by user '{user}'."
        )
        start_time = datetime.now()
        docs_to_process = input_data.docs_to_process
        md_folder_output = Path(input_data.md_output_path)

        docs_success_list = []
        docs_failed_list = []
        docs_cancelled_list = []

        if not docs_to_process:
            self.logger.error("No documents to process.")

        for doc in docs_to_process:
            try:
                if is_document_cancellation_requested(doc.knowledge_source_id):
                    self._cancelled_document(input_data, doc)
                    docs_cancelled_list.append(doc.og_filename)
                    continue

                tmp_file = doc.source_filepath
                emit_document_progress(
                    input_data.socket_id,
                    stage="extracting",
                    filename=doc.og_filename,
                    source_id=doc.knowledge_source_id,
                )

                md_pages = await self.partition_engine.run_extraction(
                    tmp_file,
                    doc.filename,
                    doc.processing.images,
                    doc.processing.tables,
                    doc.content_type,
                )  # PDF -> {'page_content': str, 'metadata': {'filename': str, 'page_number': int}}
                if is_document_cancellation_requested(doc.knowledge_source_id):
                    self._cancelled_document(input_data, doc)
                    docs_cancelled_list.append(doc.og_filename)
                    continue

                output_path = md_folder_output / sanitize_filepath(
                    doc.filename.split(".")[0]
                )
                md_list = [md_pages[i]["page_content"] for i in range(len(md_pages))]

                pages_filepath = self._save_markdown_files(
                    output_path, md_list, doc.filename
                )
                if is_document_cancellation_requested(doc.knowledge_source_id):
                    for filepath in pages_filepath:
                        Path(filepath).unlink(missing_ok=True)
                    self._cancelled_document(input_data, doc)
                    docs_cancelled_list.append(doc.og_filename)
                    continue

                self.logger.success(f"Markdown created for file '{doc.filename}'.")

                default_provenance_tracker.advance_stage(
                    doc.knowledge_source_id, "converted_md"
                )
                emit_document_progress(
                    input_data.socket_id,
                    stage="converting",
                    filename=doc.og_filename,
                    source_id=doc.knowledge_source_id,
                )
                docs_success_list.append(
                    DocumentToIngest(
                        **doc.model_dump(),
                        markdown_pages=[
                            MarkdownPage(
                                filepath=fp, knowledge_source_id=doc.knowledge_source_id
                            )
                            for fp in pages_filepath
                        ],
                    )
                )
            except Exception as e:
                self.logger.error(f"Error processing file '{doc.filename}': {e}")
                emit_document_progress(
                    input_data.socket_id,
                    stage="failed",
                    filename=doc.og_filename,
                    source_id=doc.knowledge_source_id,
                    error="Document extraction failed.",
                )
                docs_failed_list.append(
                    DocumentToDelete(
                        filename=doc.filename,
                        s3_bucket=doc.s3_bucket,
                        s3_path=doc.s3_path,
                        og_filename=doc.og_filename,
                        source_filepath=doc.source_filepath,
                    )
                )

        return OutputData(
            docs_to_ingest=docs_success_list,
            docs_to_delete=docs_failed_list,
            docs_cancelled=docs_cancelled_list,
            processing_time=(datetime.now() - start_time).total_seconds(),
            timestamp=datetime.now(timezone.utc).strftime(DATE_FORMAT),
        )

    # =================================================================================================
    # --- UTILS ---
    # =================================================================================================
    @staticmethod
    def _save_markdown_files(
        output_path: Path, markdowns: list, base_name: str
    ) -> list[str]:
        """
        Saves a list of markdown pages strings into a specific directory.
        """
        folder = output_path
        folder.mkdir(parents=True, exist_ok=True)

        results = []
        for i, content in enumerate(markdowns):
            file_name = sanitize_filepath(f"{base_name.split('.')[0]}_page{i + 1}.md")
            file_path = folder / file_name
            file_path.write_text(content, encoding="utf-8")
            results.append(str(file_path))

        return results


microservice = MdMaker()
app = microservice.app
