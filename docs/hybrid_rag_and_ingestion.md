# Vector RAG Engine & Document Ingestion Pipeline

The primary API document-ingestion path is **Temporal-orchestrated**: raw file → Markdown extraction via `md_maker` → Markdown storage in S3, chunking, and embedding/indexing via `md_ingestor` → Neo4j vector and full-text indexes. `md_maker` writes extracted Markdown pages to staging; `md_ingestor` uploads those pages to S3 and indexes their chunks. The ingestion services also expose task endpoints independently of the Temporal workflow. The system carries **UUIDv7 `KnowledgeSourceID` provenance** (`server/src/domain/knowledge/provenance.py`) into retrieval and citations.

Every document, image, web page, and external-KB chunk carries a stable `KnowledgeSourceID` (RFC 9562 UUIDv7) traced from upload (`server/src/api/ingest.py` / `DocumentToProcess`) through conversion (`md_maker`), S3 storage and chunking/embedding (`md_ingestor`), Neo4j indexing, retrieval (`normalize_nodes_to_sources`), and final citation (`Source.knowledge_source_id`).

### Live document processing status

The upload screen receives `docs-progress` Socket.IO events for its own socket while `POST /general/v0/docs/process` waits on the Temporal workflow. Events report queued, extraction/Markdown conversion, table analysis and description, chunking (with chunk count), embedding, Markdown storage, indexing, and ready/failed/cancelled states. Events emitted during page processing include that page's zero-based index and the document's page count, allowing the UI to show document-level progress without restarting at each page. The gateway and worker services share the configured Redis Socket.IO message queue so updates are delivered across process boundaries. A failed stage includes a safe user-facing error; full diagnostics remain in service logs.

### Per-document cancellation and indexing

The upload UI can stop an individual queued or active document through `POST /general/v0/docs/process/{source_id}/cancel`; other documents in the same upload continue. Cancellation is owner-scoped and recorded in Redis so the gateway and Temporal workers observe the same request. Extraction and embedding check for cancellation between processing operations; an already-running extraction or embedding request may finish before the stop takes effect.

`md_ingestor` stages all pages' chunks and embeddings in memory and writes them to the vector store once per document, rather than indexing page-by-page. If cancellation races with the final write, the ingestor removes that document's S3 Markdown and vector-store data. Temporary Markdown and upload provenance are also cleaned up. A cleanup failure is reported as a processing failure rather than a successful stop. Staging a whole document before indexing increases memory use for large documents.

---

## End-to-End Ingestion & Retrieval Architecture

```mermaid
flowchart LR
    subgraph Sources["Document Sources"]
        Upload["REST Upload (/ingest)"]
        SP["SharePoint Connector"]
        S3Raw["S3 Raw Bucket"]
    end

    subgraph Stage1["Stage 1: MD Maker (server/src/features/md_maker/)"]
        Parsers["Format Parsers<br/>PDF | Office | Generic"]
        Part["Partitioner & Table Parser<br/>(parser/table.py)"]
        VLM["Multimodal Enrichment<br/>Images | Slides | Tables | LangDet"]
        MDVal["Memory & MD Validator"]
    end

    subgraph Stage2["Stage 2: MD Ingestor (server/src/features/md_ingestor/)"]
        StoreMD["Upload Markdown pages to S3"]
        Chunk["Structure-Aware Chunker<br/>(core/chunker.py)"]
        Embed["Batch Embedder<br/>(core/embedder.py)"]
    end

    subgraph Stores["Knowledge Stores"]
        S3MD[("S3 Markdown Store")]
        Neo4j[("Neo4j Vector & Full-Text Indexes")]
    end

    subgraph Retrieval["Stage 3: Knowledge Retrieval (server/src/features/rag/knowledge/)"]
        Filter["Metadata & RBAC Filters<br/>(retrieval/filters.py)"]
        Retriever["Vector + Full-Text Retriever<br/>(retrieval/retriever.py)"]
        Rerank["Cross-Encoder / LLM Reranker<br/>(retrieval/reranker.py)"]
    end

    Upload & SP & S3Raw --> Parsers
    Parsers --> Part --> VLM --> MDVal
    MDVal --> StoreMD --> S3MD
    StoreMD --> Chunk
    Chunk --> Embed --> Neo4j

    Filter --> Retriever
    Neo4j --> Retriever --> Rerank
```

---

## Stage 1: Document Conversion (`server/src/features/md_maker/`)

The **`md_maker`** microservice converts heterogeneous enterprise files into clean, self-contained, semantically enriched Markdown documents.

### 1. Multi-Format Parsers (`core/parser/`)
- **`pdf.py`**: Extracts text blocks, layout coordinates, embedded images, and multi-column structures from PDF documents.
- **`office.py`**: Parses Microsoft Office formats (`.docx`, `.pptx`, `.xlsx`), preserving slide boundaries, speaker notes, sheet names, and document hierarchy.
- **`generic.py`**: Handles Markdown, plain text, CSV, HTML, and structured text files.

### 2. Structural Partitioning & Table Enrichment
- **`core/partitioner.py`**: Splits raw parsed elements into typed blocks (Headings, Narrative Text, Tables, Figures, Slides).
- **`server/src/shared/document_processing/parser/table.py`**: Reconstructs complex tables into valid Markdown tables and invokes `server/src/shared/document_processing/services/llm_service.py` with `core/prompts/table_descr.md` to generate a natural-language semantic summary of each table's contents and metrics.

### 3. Multimodal & Linguistic Enrichment
- **Image Description (`core/prompts/img_descr.md`)**: Vision-Language Models (VLMs) describe charts, diagrams, schematics, and screenshots embedded in PDFs/documents so visual knowledge becomes searchable via text and vector queries.
- **Slide Description (`core/prompts/slide_descr.md`)**: Synthesizes slide visuals + bullet points + speaker notes into cohesive slide-level summaries.
- **Language Detection (`core/utils/language_detector.py` & `core/prompts/lang_det.md`)**: Tags each document and section with ISO language codes (e.g., `en`, `it`, `zh`) for downstream filtering and tokenizer selection.
- **Validation (`core/memory/manager.py` & `core/memory/validator.py`)**: Ensures generated Markdown conforms to `server/src/shared/schema/documents.py` before persisting to S3 (`server/src/shared/connectors/s3/manager.py`).

---

## Stage 2: Chunking & Vector Indexing (`server/src/features/md_ingestor/`)

The **`md_ingestor`** microservice consumes validated Markdown from `md_maker` (directly via HTTP or orchestrated asynchronously via Temporal `activities.py`).

1. **Structure-Aware Chunking (`core/chunker.py`)**:
   - Respects Markdown heading hierarchies (`#`, `##`, `###`), code fences, and table boundaries so tables and semantic sections are not arbitrarily severed mid-row.
   - Attaches rich provenance metadata to every chunk: `document_id`, `filename`, `page_number`, `section_title`, `language`, `source_type` (S3/SharePoint/Upload), and access-control tags.
2. **Dense Vector Embedding (`core/embedder.py`)**:
   - Computes dense vector representations using the configured embedding model in `models.yaml` and `server/src/shared/models/manager.py`; cancellation checks stop further embedding work.
3. **Vector Indexing (`core/ingestor.py` & `src/domain/knowledge/vector/`)**:
   - Stages all pages for a document before converting its embedded chunks and metadata into vector-store records.
   - Upserts chunk text, embeddings, and metadata into Neo4j via `server/src/domain/knowledge/vector/manager.py`.

## Stage 3: Knowledge-Retrieval (`server/src/features/rag/knowledge/`)

When a user or agent submits a query, the retriever executes vector and full-text searches against the Neo4j indexes:

### 1. Pre-Retrieval Metadata & Security Filtering (`retrieval/filters.py`)
- Translates user RBAC permissions and selected documents, pages, and chunks into backend-native predicates for the indexed chunks.
- Verified by `server/tests/test_retriever_filters.py`.

### 2. Hybrid Vector and Full-Text Retrieval (`retrieval/retriever.py`)
- Encodes the user query and searches the vector index for semantically similar chunks.
- Searches the full-text index for keyword matches, combines the candidate rankings, and returns the top results.
- Applies the same visibility and selection filters to both searches.
