import asyncio
from types import SimpleNamespace

import pytest

from src.shared.errors import FileProcessingError
from src.shared.document_cancellation import DocumentProcessingCancelled
from src.features.md_ingestor.core.embedder import Embedder


class FakeLogger:
    user = None

    def time(self, *_args, **_kwargs):
        """Record a timing message for the test."""
        pass

    def info(self, *_args, **_kwargs):
        """Record an informational message for the test."""
        pass

    def warning(self, *_args, **_kwargs):
        """Record a warning message for the test."""
        pass

    def success(self, *_args, **_kwargs):
        """Record a success message for the test."""
        pass

    def error(self, *_args, **_kwargs):
        """Record an error message for the test."""
        pass


class FakeEmbeddingEngine:
    model_name = "test-embedding-model"

    def __init__(self, result=None, error=None):
        """Initialize this test helper."""
        self.result = result
        self.error = error

    async def aget_text_embedding(self, _text):
        """Return fake text embeddings asynchronously."""
        if self.error:
            raise self.error
        return self.result


def make_embedder(engine):
    """Create the embedder used by the tests."""
    embedder = object.__new__(Embedder)
    embedder.logger = FakeLogger()
    embedder.embedding_engine = engine
    embedder._provider = "test"
    embedder.token_repo = SimpleNamespace(save=lambda **_kwargs: None)
    return embedder


def test_run_embedder_propagates_embedding_failures():
    """Test that run embedder propagates embedding failures."""
    embedder = make_embedder(FakeEmbeddingEngine(error=ValueError("provider failed")))

    with pytest.raises(FileProcessingError, match="provider failed") as error:
        asyncio.run(embedder.run_embedder([{"text": "document text"}], "document.md"))

    assert error.value.error_type == "EmbeddingError"
    assert isinstance(error.value.__cause__, ValueError)


def test_run_embedder_skips_empty_chunks_and_embeds_remaining_chunks():
    """Test that run embedder skips empty chunks and embeds remaining chunks."""
    embedder = make_embedder(FakeEmbeddingEngine(result=[0.1, 0.2]))
    elements = [{"text": "  "}, {"text": "document text"}]

    result = asyncio.run(embedder.run_embedder(elements, "document.md"))

    assert len(result) == 1
    assert result[0]["text"] == "document text"
    assert result[0]["embeddings"] == [0.1, 0.2]


def test_run_embedder_rejects_documents_with_only_empty_chunks():
    """Test that run embedder rejects documents with only empty chunks."""
    embedder = make_embedder(FakeEmbeddingEngine(result=[0.1, 0.2]))

    with pytest.raises(FileProcessingError, match="No non-empty chunks"):
        asyncio.run(embedder.run_embedder([{"text": ""}], "document.md"))


def test_run_embedder_propagates_document_cancellation(monkeypatch):
    """Cancellation stops embedding without being converted to a processing error."""
    embedder = make_embedder(FakeEmbeddingEngine(result=[0.1, 0.2]))

    def cancel(_source_id):
        """Simulate cancellation at an embedding checkpoint."""
        raise DocumentProcessingCancelled()

    monkeypatch.setattr(
        "src.features.md_ingestor.core.embedder.raise_if_document_cancelled", cancel
    )

    with pytest.raises(DocumentProcessingCancelled):
        asyncio.run(
            embedder.run_embedder(
                [{"text": "document text"}],
                "document.md",
                knowledge_source_id="source-123",
            )
        )
