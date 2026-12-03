import redis

from src.shared.realtime import _redis_url

CANCELLATION_TTL_SECONDS = 24 * 60 * 60
_redis: redis.Redis | None = None


class DocumentProcessingCancelled(Exception):
    """Raised when an upload is cancelled before document indexing completes."""


def _client() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.Redis.from_url(_redis_url(), decode_responses=True)
    return _redis


def _key(source_id: str) -> str:
    return f"document-processing:{source_id}"


def register_document_processing(source_id: str, owner: str) -> None:
    client = _client()
    key = _key(source_id)
    client.hset(key, mapping={"status": "active", "owner": owner})
    client.expire(key, CANCELLATION_TTL_SECONDS)


def request_document_cancellation(source_id: str, owner: str) -> bool | None:
    result = _client().eval(
        """
        local status = redis.call('HGET', KEYS[1], 'status')
        local registered_owner = redis.call('HGET', KEYS[1], 'owner')
        if not status or registered_owner ~= ARGV[1] then
            return -1
        end
        if status == 'active' then
            redis.call('HSET', KEYS[1], 'status', 'cancel_requested')
            redis.call('EXPIRE', KEYS[1], ARGV[2])
            return 1
        end
        if status == 'cancel_requested' then
            return 1
        end
        return 0
        """,
        1,
        _key(source_id),
        owner,
        CANCELLATION_TTL_SECONDS,
    )
    return None if result == -1 else bool(result)


def is_document_cancellation_requested(source_id: str | None) -> bool:
    return bool(source_id) and (
        _client().hget(_key(source_id), "status") == "cancel_requested"
    )


def raise_if_document_cancelled(source_id: str | None) -> None:
    if is_document_cancellation_requested(source_id):
        raise DocumentProcessingCancelled()


def complete_document_processing(source_id: str) -> bool:
    result = _client().eval(
        """
        local status = redis.call('HGET', KEYS[1], 'status')
        if status == 'cancel_requested' then
            return 0
        end
        if status ~= 'completed' then
            redis.call('HSET', KEYS[1], 'status', 'completed')
            redis.call('EXPIRE', KEYS[1], ARGV[1])
        end
        return 1
        """,
        1,
        _key(source_id),
        CANCELLATION_TTL_SECONDS,
    )
    return bool(result)


def clear_document_processing(source_id: str) -> None:
    _client().delete(_key(source_id))
