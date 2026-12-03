from pathlib import Path


def test_features_and_shared_code_follow_current_layout():
    """Test that feature services and shared modules use the current package layout."""
    src_dir = Path(__file__).parents[1] / "src"
    features_dir = src_dir / "features"
    shared_dir = src_dir / "shared"
    rag_dir = features_dir / "rag"
    assert (rag_dir / "chat" / "app.py").is_file()
    assert (rag_dir / "knowledge_retrieval" / "app.py").is_file()
    assert (features_dir / "authentication" / "app.py").is_file()
    assert (features_dir / "md_maker" / "app.py").is_file()
    assert (features_dir / "md_ingestor" / "app.py").is_file()
    assert (features_dir / "temporal" / "worker.py").is_file()
    assert not (src_dir / "services").exists()
    assert not (src_dir / "common").exists()
    assert (shared_dir / "microservices" / "base.py").is_file()
    assert (shared_dir / "microservices" / "schemas.py").is_file()
    assert (shared_dir / "document_processing").is_dir()
