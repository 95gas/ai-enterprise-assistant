import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.features.md_ingestor.core import ingestor as ingestor_module
from src.features.md_ingestor.core.ingestor import DocIngestor
from src.shared.document_cancellation import DocumentProcessingCancelled


class FakeLogger:
    def info(self, *_args, **_kwargs):
        pass

    def error(self, *_args, **_kwargs):
        pass


def make_ingestor(monkeypatch, cancel_check=None):
    ingestor = object.__new__(DocIngestor)
    ingestor.logger = FakeLogger()
    ingestor.vector_manager = object()
    ingestor._handle_vector_storage = lambda **_kwargs: None
    monkeypatch.setattr(
        ingestor_module,
        "raise_if_document_cancelled",
        cancel_check or (lambda _source_id: None),
    )
    return ingestor


def make_document(tmp_path: Path, page_count: int):
    pages = []
    for index in range(page_count):
        path = tmp_path / f"page-{index}.md"
        path.touch()
        pages.append(SimpleNamespace(filepath=str(path), s3_page=f"page-{index}"))
    return SimpleNamespace(
        filename="manual.pdf",
        og_filename="manual.pdf",
        knowledge_source_id="source-123",
        markdown_pages=pages,
    )


def test_ingest_document_writes_all_pages_together(monkeypatch, tmp_path):
    """All page chunks are persisted in one document-level write."""
    ingestor = make_ingestor(monkeypatch)
    document = make_document(tmp_path, page_count=3)
    processed_pages = []
    writes = []

    async def process_page(**kwargs):
        processed_pages.append(kwargs["page_index"])
        return [{"page": kwargs["page_index"]}]

    ingestor._run_ingest = process_page
    ingestor._handle_vector_storage = lambda **kwargs: writes.append(kwargs["elements"])

    asyncio.run(ingestor._ingest_document(document))

    assert processed_pages == [0, 1, 2]
    assert writes == [[{"page": 0}, {"page": 1}, {"page": 2}]]


def test_cancelled_ingest_never_writes_partial_pages(monkeypatch, tmp_path):
    """Cancellation between pages discards staged chunks without indexing them."""
    checks = 0

    def cancel_before_second_page(_source_id):
        nonlocal checks
        checks += 1
        if checks == 2:
            raise DocumentProcessingCancelled()

    ingestor = make_ingestor(monkeypatch, cancel_before_second_page)
    document = make_document(tmp_path, page_count=2)
    writes = []

    async def process_page(**kwargs):
        return [{"page": kwargs["page_index"]}]

    ingestor._run_ingest = process_page
    ingestor._handle_vector_storage = lambda **kwargs: writes.append(kwargs["elements"])

    with pytest.raises(DocumentProcessingCancelled):
        asyncio.run(ingestor._ingest_document(document))

    assert writes == []
