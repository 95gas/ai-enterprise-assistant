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
