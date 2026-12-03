from src.features.temporal.config import temporal_enabled


def test_temporal_is_opt_in(monkeypatch):
    """Test that temporal is opt in."""
    monkeypatch.delenv("TEMPORAL_ENABLED", raising=False)
    assert temporal_enabled() is False

    monkeypatch.setenv("TEMPORAL_ENABLED", "true")
    assert temporal_enabled() is True
