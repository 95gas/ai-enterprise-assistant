import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
import redis
from fastapi import HTTPException

from src.shared.microservices.base import Microservice


class _ConcreteMicroservice(Microservice):
    async def process_request(self, input_data, user, task_id):
        raise NotImplementedError


def _service_with_redis(redis_client):
    service = object.__new__(_ConcreteMicroservice)
    service.redis = redis_client
    service.logger = Mock()
    return service


def test_task_save_fails_explicitly_when_redis_is_unavailable():
    client = AsyncMock()
    client.set.side_effect = redis.exceptions.ConnectionError("offline")
    service = _service_with_redis(client)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(service._save_task("task-id", {"status": "PENDING"}))

    assert exc_info.value.status_code == 503
    client.set.assert_awaited_once()


def test_task_lookup_fails_explicitly_when_redis_is_unavailable():
    client = AsyncMock()
    client.get.side_effect = redis.exceptions.TimeoutError("timed out")
    service = _service_with_redis(client)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(service._get_task("task-id"))

    assert exc_info.value.status_code == 503
