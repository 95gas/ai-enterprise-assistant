from pathlib import Path

from src.shared.schema.documents import (
    DocumentToIngest,
    DocumentToProcess,
    MarkdownPage,
)
from src.domain.knowledge.provenance import ProvenanceTracker, generate_uuid7, is_valid_uuid7
from src.features.chat.schemas.schemas import Source


def test_uuid7_generation_and_validation():
    """Test that uuid7 generation and validation."""
    ksid = generate_uuid7()
    assert is_valid_uuid7(ksid) is True
    assert is_valid_uuid7("not-a-uuid") is False
    assert is_valid_uuid7("550e8400-e29b-41d4-a716-446655440000") is False  # UUIDv4


def test_provenance_tracker_traces_full_lifecycle():
    """Test that provenance tracker traces full lifecycle."""
    tracker = ProvenanceTracker()
    ksid = generate_uuid7()
    rec = tracker.register(
        "doc",
        knowledge_source_id=ksid,
        filename="policy.pdf",
        s3_bucket="shared",
        s3_key="Common/policy.pdf",
        uploaded_by="alice@askme.local",
    )
    assert rec.stage == "uploaded"

    for stage in (
        "converted_md",
        "stored_s3",
        "chunked",
        "embedded",
        "indexed_neo4j",
        "retrieved",
        "cited",
    ):
        tracker.advance_stage(
            ksid, stage, neo4j_node_id="node-1" if stage == "indexed_neo4j" else None
        )

    final = tracker.get(ksid)
    assert final is not None
    assert final.stage == "cited"
    assert final.neo4j_node_ids == ["node-1"]


def test_document_and_source_schemas_carry_stable_knowledge_source_id():
    """Test that document and source schemas carry stable knowledge source id."""
    doc = DocumentToProcess(
        filename="manual.pdf",
        visibility_groups=["all"],
        content_type="application/pdf",
        uploaded_by="alice@askme.local",
        s3_bucket="shared",
        s3_path="Common",
        og_last_modified="2026/01/01 00:00:00",
        og_filename="manual.pdf",
        source_filepath=Path("/tmp/manual.pdf"),
    )
    assert is_valid_uuid7(doc.knowledge_source_id)

    ingested = DocumentToIngest(
        **doc.model_dump(),
        markdown_pages=[
            MarkdownPage(
                filepath="/tmp/manual_page1.md",
                knowledge_source_id=doc.knowledge_source_id,
            )
        ],
    )
    assert ingested.knowledge_source_id == doc.knowledge_source_id

    src = Source(
        type="docs",
        knowledge_source_id=doc.knowledge_source_id,
        source_kind="doc",
        filename="manual.pdf",
        id="node-1",
    )
    assert src.domain.knowledge_source_id == doc.knowledge_source_id
