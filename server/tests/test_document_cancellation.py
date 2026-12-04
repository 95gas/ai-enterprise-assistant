from src.shared import document_cancellation


class FakeRedis:
    def __init__(self):
        """Initialize in-memory hashes for cancellation-state tests."""
        self.hashes = {}

    def hset(self, key, mapping):
        """Update a fake Redis hash with the supplied fields."""
        self.hashes.setdefault(key, {}).update(mapping)

    def hget(self, key, field):
        """Return a field from a fake Redis hash."""
        return self.hashes.get(key, {}).get(field)

    def expire(self, *_args):
        """Accept expiration calls without expiring in-memory test state."""
        return True

    def delete(self, key):
        """Delete a fake Redis hash."""
        self.hashes.pop(key, None)

    def eval(self, script, _key_count, key, *args):
        """Emulate the cancellation and completion Redis scripts."""
        state = self.hashes.get(key, {})
        if "registered_owner" in script:
            owner, _ttl = args
            if not state or state.get("owner") != owner:
                return -1
            if state.get("status") != "active":
                return int(state.get("status") == "cancel_requested")
            state["status"] = "cancel_requested"
            return 1

        _ttl = args[0]
        if state.get("status") == "cancel_requested":
            return 0
        state["status"] = "completed"
        return 1


def test_document_cancellation_is_owner_scoped_and_terminal(monkeypatch):
    """Only the owning user can stop an active document, and completion closes it."""
    fake_redis = FakeRedis()
    monkeypatch.setattr(document_cancellation, "_redis", fake_redis)
    source_id = "source-123"

    document_cancellation.register_document_processing(source_id, "owner@example.com")
    assert (
        document_cancellation.request_document_cancellation(
            source_id, "other@example.com"
        )
        is None
    )
    assert document_cancellation.request_document_cancellation(
        source_id, "owner@example.com"
    )
    assert document_cancellation.request_document_cancellation(
        source_id, "owner@example.com"
    )
    assert document_cancellation.is_document_cancellation_requested(source_id)
    assert not document_cancellation.complete_document_processing(source_id)

    document_cancellation.clear_document_processing(source_id)
    document_cancellation.register_document_processing(source_id, "owner@example.com")
    assert document_cancellation.complete_document_processing(source_id)
    assert not document_cancellation.request_document_cancellation(
        source_id, "owner@example.com"
    )
