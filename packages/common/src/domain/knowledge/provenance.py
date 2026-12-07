"""Knowledge subsystem provenance tracing with stable UUIDv7 KnowledgeSourceIDs."""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Literal, NewType, Optional

from pydantic import BaseModel, Field

KnowledgeSourceID = NewType("KnowledgeSourceID", str)
KnowledgeSourceType = Literal["doc", "image", "web", "external_kb"]


def generate_uuid7(timestamp_ms: Optional[int] = None) -> KnowledgeSourceID:
    """Generate an RFC 9562 compliant UUIDv7 string."""
    ms = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    rand_bytes = os.urandom(10)
    rand_a = int.from_bytes(rand_bytes[:2], "big") & 0x0FFF
    rand_b = int.from_bytes(rand_bytes[2:], "big") & 0x3FFFFFFFFFFFFFFF

    value = (ms & 0xFFFFFFFFFFFF) << 80
    value |= 0x7 << 76
    value |= rand_a << 64
    value |= 0x2 << 62
    value |= rand_b
    return KnowledgeSourceID(str(uuid.UUID(int=value)))


def is_valid_uuid7(value: Optional[str]) -> bool:
    """Return True when value is a valid RFC 9562 UUIDv7 string."""
    if not value or not isinstance(value, str):
        return False
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return parsed.version == 7


class KnowledgeSourceRecord(BaseModel):
    """Canonical provenance record traced from upload through retrieval to citation."""

    knowledge_source_id: str = Field(default_factory=generate_uuid7)
    source_type: KnowledgeSourceType
    parent_source_id: Optional[str] = None
    filename: Optional[str] = None
    origin_uri: Optional[str] = None
    s3_bucket: Optional[str] = None
    s3_key: Optional[str] = None
    neo4j_node_ids: List[str] = Field(default_factory=list)
    chunk_index: Optional[int] = None
    uploaded_by: Optional[str] = None
    stage: Literal[
        "uploaded",
        "converted_md",
        "stored_s3",
        "chunked",
        "embedded",
        "indexed_neo4j",
        "retrieved",
        "cited",
    ] = "uploaded"
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class ProvenanceTracker:
    """Tracks KnowledgeSourceID lineage across ingestion, retrieval, and citation."""

    def __init__(self) -> None:
        """Initialize the ProvenanceTracker instance."""
        self._records: Dict[str, KnowledgeSourceRecord] = {}

    def register(
        self,
        source_type: KnowledgeSourceType,
        *,
        knowledge_source_id: Optional[str] = None,
        parent_source_id: Optional[str] = None,
        filename: Optional[str] = None,
        origin_uri: Optional[str] = None,
        s3_bucket: Optional[str] = None,
        s3_key: Optional[str] = None,
        chunk_index: Optional[int] = None,
        uploaded_by: Optional[str] = None,
    ) -> KnowledgeSourceRecord:
        """Register the requested value."""
        ksid = (
            knowledge_source_id
            if is_valid_uuid7(knowledge_source_id)
            else generate_uuid7()
        )
        record = KnowledgeSourceRecord(
            knowledge_source_id=ksid,
            source_type=source_type,
            parent_source_id=parent_source_id,
            filename=filename,
            origin_uri=origin_uri,
            s3_bucket=s3_bucket,
            s3_key=s3_key,
            chunk_index=chunk_index,
            uploaded_by=uploaded_by,
        )
        self._records[ksid] = record
        return record

    def advance_stage(
        self,
        knowledge_source_id: str,
        stage: Literal[
            "uploaded",
            "converted_md",
            "stored_s3",
            "chunked",
            "embedded",
            "indexed_neo4j",
            "retrieved",
            "cited",
        ],
        *,
        s3_key: Optional[str] = None,
        neo4j_node_id: Optional[str] = None,
    ) -> Optional[KnowledgeSourceRecord]:
        """Advance the provenance record to the next processing stage."""
        record = self._records.get(knowledge_source_id)
        if record is None:
            return None
        record.stage = stage
        if s3_key:
            record.s3_key = s3_key
        if neo4j_node_id and neo4j_node_id not in record.neo4j_node_ids:
            record.neo4j_node_ids.append(neo4j_node_id)
        return record

    def get(self, knowledge_source_id: str) -> Optional[KnowledgeSourceRecord]:
        """Return the requested value."""
        return self._records.get(knowledge_source_id)

    def remove(self, knowledge_source_id: str) -> Optional[KnowledgeSourceRecord]:
        """Remove a source record after its upload is cancelled."""
        return self._records.pop(knowledge_source_id, None)

    def all_records(self) -> List[KnowledgeSourceRecord]:
        """Return all provenance records."""
        return list(self._records.values())


default_provenance_tracker = ProvenanceTracker()
