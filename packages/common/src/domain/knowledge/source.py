from typing import Literal

from pydantic import BaseModel, Field

from src.domain.knowledge.provenance import generate_uuid7


class Source(BaseModel):
    type: Literal["docs", "web", "provided", "produced", "image", "external_kb"] = (
        Field(
            description="- 'docs' for retrieved sources from the Neo4J database; "
            "- 'web' for sources retrieved using SearXNG; "
            "- 'provided' for sources provided in input by the user; "
            "- 'produced' for sources produced by the Assistant during the "
            "current interaction; "
            "- 'image' for image sources; "
            "- 'external_kb' for external knowledge base chunks."
        )
    )
    knowledge_source_id: str = Field(
        default_factory=generate_uuid7,
        description=(
            "Stable UUIDv7 provenance identifier traced from upload through "
            "retrieval through citation."
        ),
    )
    source_kind: Literal["doc", "image", "web", "external_kb"] | None = Field(
        default=None, description="Canonical provenance kind for the knowledge source."
    )
    filename: str = Field(description="The name of the document or the web page.")
    text: str | None = Field(default=None, description="The content of the Source.")
    chunk_number: int | None = Field(
        default=1, description="Number of the chunk in the document."
    )
    reference_index: list[int] | None = Field(
        default=None,
        description=(
            "Only for 'docs': where the Source starts and ends inside the "
            "document page (e.g. [start_index, stop_index])."
        ),
    )
    s3_bucket: str | None = Field(
        default=None,
        description="Only for 'docs': bucket where the document is stored in S3.",
    )
    s3_path: str | None = Field(
        default=None, description="Only for 'docs': path to the document folder in S3."
    )
    s3_page: str | None = Field(
        default=None, description="Only for 'docs': document markdown page name in S3."
    )
    uri: str | None = Field(
        default=None, description="Direct link to the original file."
    )
    reference_id: int | None = Field(
        default=None, description="The id referenced by the Assistant in the chat."
    )
    id: str = Field(
        description="- 'docs': node.id_ retrieved from the Neo4j; "
        "- 'web': hash of the href or body of the webpage."
    )

    model_config = {"exclude_none": True}
