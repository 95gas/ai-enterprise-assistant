from src.shared.connectors.neo4j.manager import Neo4jDBManager


def test_create_vector_store_uses_valid_cypher_index_config_keys(monkeypatch):
    """Test that vector index configuration keys are escaped Cypher identifiers."""
    manager = object.__new__(Neo4jDBManager)
    queries = []
    monkeypatch.setattr(
        manager,
        "query_graph_db",
        lambda query, params=None: queries.append(query),
    )

    manager.create_vector_store(embedding_dimensions=4096)

    assert queries[0] == (
        "CREATE VECTOR INDEX vector IF NOT EXISTS FOR (node:Chunk) "
        "ON (node.embedding) OPTIONS {indexConfig: {"
        "`vector.dimensions`: 4096, "
        "`vector.similarity_function`: 'cosine'}}"
    )


def test_get_document_metadata_uses_exact_parameterized_lookup(monkeypatch):
    manager = object.__new__(Neo4jDBManager)
    calls = []

    def fake_query(query, params=None):
        calls.append((query, params))
        return [
            ["visibility_groups", "uploaded_by"],
            [["engineering"], "alice@example.com"],
        ]

    monkeypatch.setattr(manager, "query_graph_db", fake_query)

    metadata = manager.get_document_metadata("shared", "Common", "plan.pdf")

    assert metadata == {
        "visibility_groups": ["engineering"],
        "uploaded_by": "alice@example.com",
    }
    assert calls[0][1] == {
        "s3_bucket": "shared",
        "s3_path": "Common",
        "filename": "plan.pdf",
    }


def test_get_document_metadata_returns_none_when_missing(monkeypatch):
    manager = object.__new__(Neo4jDBManager)
    monkeypatch.setattr(manager, "query_graph_db", lambda *_args, **_kwargs: [[]])

    assert manager.get_document_metadata("shared", "Common", "missing.pdf") is None
