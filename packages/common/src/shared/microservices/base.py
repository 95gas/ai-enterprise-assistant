from __future__ import annotations

import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from typing import Any, Generic, TypeVar

import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException, Request
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from config.settings import SettingsManager
from src.security.jwt_manager import jwt_manager
from src.shared.logging.logger import DebugLogger
from src.shared.microservices.schemas import TaskStatusResponse, TaskSubmission
from src.shared.telemetry import configure_fastapi_metrics

InputT = TypeVar("InputT")
OutputT = TypeVar("OutputT")
settings = SettingsManager.get_instance().get_settings()
TASK_TTL = settings.microservices.task_ttl


class Microservice(Generic[InputT, OutputT]):
    """Base for service processes that execute work as Temporal activities.

    Normal work is polled from Temporal task queues, so a pod restart cannot
    discard it as happened with process-local task callbacks. Issuer-protected
    synchronous compatibility routes remain for older Temporal histories.
    """

    def __init__(self, input_model: type[InputT], output_model: type[OutputT]):
        self.logger = DebugLogger(
            class_name=self.__class__.__name__, main_feature="MAIN", user="system"
        )
        self.input_model = input_model
        self.output_model = output_model
        self._lifespan_handlers: list[tuple[Any, Any]] = []
        self.app = FastAPI(title=self.__class__.__name__, lifespan=self._lifespan)
        self._temporal_worker = None
        self._temporal_worker_task: asyncio.Task | None = None
        self._temporal_connected = False
        redis_url = os.getenv("REDIS_URL", getattr(settings.redis, "url", None))
        if redis_url:
            self.redis = aioredis.from_url(redis_url, decode_responses=True)
        else:
            self.redis = aioredis.Redis(
                host=os.getenv("REDIS_HOST", getattr(settings.redis, "host", "localhost")),
                port=int(os.getenv("REDIS_PORT", getattr(settings.redis, "port", 6379))),
                password=os.getenv("REDIS_PASSWORD", getattr(settings.redis, "password", None)),
                db=int(os.getenv("REDIS_DB", getattr(settings.redis, "db", 0))),
                decode_responses=True,
            )

        service_name = {
            "MdMaker": "md-maker",
            "MdIngestor": "md-ingestor",
        }.get(type(self).__name__, type(self).__name__.lower())
        configure_fastapi_metrics(self.app, service_name)

        @self.app.get("/healthcheck")
        async def healthcheck() -> dict[str, str]:
            """Report service and Temporal worker readiness."""
            if (
                not self._temporal_connected
                or self._temporal_worker_task is None
                or self._temporal_worker_task.done()
            ):
                from fastapi import HTTPException

                raise HTTPException(status_code=503, detail="Temporal worker unavailable")
            try:
                await self.redis.ping()
            except (RedisConnectionError, RedisTimeoutError) as exc:
                raise HTTPException(
                    status_code=503, detail="Task compatibility store unavailable."
                ) from exc
            return {"status": "ok", "temporal_worker": "ready"}

        self._register_internal_routes()

    def _register_internal_routes(self) -> None:
        """Expose synchronous execution only to Temporal orchestration workers."""

        async def execute_internal(request: Request, body: self.input_model):
            user, task_id = self.authenticate_temporal_activity(request)
            return await self._process_request(body, user, task_id)

        execute_internal.__annotations__["body"] = self.input_model
        self.app.add_api_route(
            "/internal/execute",
            execute_internal,
            methods=["POST"],
            response_model=self.output_model,
            name="Execute Temporal Activity",
        )

    @staticmethod
    def authenticate_temporal_activity(
        request: Request, require_task_id: bool = True
    ) -> tuple[str, str | None]:
        """Authenticate the Temporal-only execution endpoint and its task ID."""
        internal_secret = os.getenv("TEMPORAL_ACTIVITY_JWT_SECRET") or os.getenv(
            "JWT_SECRET", ""
        )
        if len(internal_secret) < 32:
            raise HTTPException(
                status_code=503,
                detail="Temporal activity authentication is not configured.",
            )
        user = jwt_manager.authenticate_request(
            request,
            expected_issuer="temporal_orchestrator",
            verification_secret=internal_secret,
        )
        task_id = request.headers.get("X-Temporal-Task-ID", "").strip()
        if require_task_id and not task_id:
            raise HTTPException(status_code=400, detail="Temporal task ID is required.")
        return user, task_id or None

    @staticmethod
    def authenticate_legacy_temporal_activity(
        request: Request,
    ) -> tuple[str, str | None]:
        """Accept the old shared-key caller only on rollout compatibility routes."""
        try:
            return Microservice.authenticate_temporal_activity(
                request, require_task_id=False
            )
        except HTTPException:
            user = jwt_manager.authenticate_request(
                request, expected_issuer="temporal_orchestrator"
            )
            task_id = request.headers.get("X-Temporal-Task-ID", "").strip()
            return user, task_id or None

    def register_legacy_task_status_route(self) -> None:
        """Retain status reads for old Temporal histories during upgrades."""

        async def get_task_status(request: Request, task_id: str):
            user = jwt_manager.authenticate_request(
                request, expected_issuer="temporal_orchestrator"
            )
            task = await self._get_task(task_id)
            if task is None or task.get("user") != user:
                raise HTTPException(status_code=404, detail="Task not found.")
            return task

        self.app.add_api_route(
            "/tasks/{task_id}",
            get_task_status,
            methods=["GET"],
            response_model=TaskStatusResponse[self.output_model],
            name="Temporal compatibility task status",
        )

    async def run_legacy_temporal_task(
        self, request: Request, body: InputT, processor: Any, task_label: str
    ) -> TaskSubmission:
        """Execute synchronously for old workflow histories; never spawn a task."""
        user, supplied_task_id = self.authenticate_legacy_temporal_activity(request)
        task_id = supplied_task_id or str(uuid.uuid4())
        existing = await self._get_task(task_id)
        if existing and existing.get("status") == "COMPLETED":
            if existing.get("user") != user:
                raise HTTPException(status_code=404, detail="Task not found.")
            return TaskSubmission(
                task_id=task_id,
                status="COMPLETED",
                message="Task already completed.",
            )
        task = {
            "task_id": task_id,
            "status": "PROCESSING",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "user": user,
            "result": None,
            "error": None,
        }
        await self._save_task(task_id, task)
        try:
            result = await processor(body, user, task_id)
            task.update(status="COMPLETED", result=result.model_dump(mode="json"))
            await self._save_task(task_id, task)
            self.logger.info(f"Completed compatibility task {task_id} ({task_label}).")
        except Exception as exc:
            task.update(status="FAILED", error=str(exc))
            await self._save_task(task_id, task)
            self.logger.error(
                f"Compatibility task {task_id} ({task_label}) failed: {exc}",
                exc_info=True,
            )
        return TaskSubmission(
            task_id=task_id,
            status="PENDING",
            message="Synchronous compatibility execution completed; poll for result.",
        )

    async def _save_task(self, task_id: str, task: dict[str, Any]) -> None:
        try:
            await self.redis.set(
                f"task:{task_id}", json.dumps(task, default=str), ex=TASK_TTL
            )
        except (RedisConnectionError, RedisTimeoutError) as exc:
            raise HTTPException(
                status_code=503, detail="Task compatibility store unavailable."
            ) from exc

    async def _get_task(self, task_id: str) -> dict[str, Any] | None:
        try:
            payload = await self.redis.get(f"task:{task_id}")
        except (RedisConnectionError, RedisTimeoutError) as exc:
            raise HTTPException(
                status_code=503, detail="Task compatibility store unavailable."
            ) from exc
        return json.loads(payload) if payload else None

    def register_temporal_worker(
        self,
        *,
        task_queue: str,
        activities: list[Any],
        max_concurrent_activities: int = 1,
    ) -> None:
        """Start a dedicated Temporal activity poller with the ASGI service."""

        async def start_worker() -> None:
            if os.getenv("TEMPORAL_ENABLED", "false").strip().lower() not in {
                "1",
                "true",
                "yes",
            }:
                raise RuntimeError(
                    "Temporal execution is required for this service; set TEMPORAL_ENABLED=true."
                )
            try:
                from temporalio.client import Client
                from temporalio.worker import Worker
            except ImportError as exc:
                raise RuntimeError("The Temporal Python SDK is required.") from exc

            address = os.getenv("TEMPORAL_ADDRESS", "localhost:7233")
            namespace = os.getenv("TEMPORAL_NAMESPACE", "default")
            client = await Client.connect(address, namespace=namespace)
            worker = Worker(
                client,
                task_queue=task_queue,
                activities=activities,
                max_concurrent_activities=max_concurrent_activities,
            )
            self._temporal_worker = worker
            self._temporal_worker_task = asyncio.create_task(worker.run())
            await asyncio.sleep(0)
            if self._temporal_worker_task.done():
                await self._temporal_worker_task
            self._temporal_connected = True
            self.logger.info(
                f"Temporal activity worker listening on queue '{task_queue}'."
            )

        async def stop_worker() -> None:
            self._temporal_connected = False
            if self._temporal_worker is not None:
                await self._temporal_worker.shutdown()
            if self._temporal_worker_task is not None:
                await self._temporal_worker_task

        self._lifespan_handlers.append((start_worker, stop_worker))

    @asynccontextmanager
    async def _lifespan(self, app: FastAPI):
        """Run registered service startup and shutdown handlers with the ASGI app."""
        shutdown_handlers = []
        try:
            for start_handler, stop_handler in self._lifespan_handlers:
                # Include the matching shutdown even if startup partially succeeds
                # and then raises (for example, after creating a worker task).
                shutdown_handlers.append(stop_handler)
                await start_handler()
            yield
        finally:
            for stop_handler in reversed(shutdown_handlers):
                await stop_handler()

    async def _process_request(self, input_data: Any, user: str, task_id: str) -> Any:
        """Run the existing service processor from a Temporal activity."""
        return await self.process_request(input_data, user, task_id)

    @asynccontextmanager
    async def temporal_activity_heartbeat(self, details: str):
        """Heartbeat long-running service activities while their async work runs."""
        from temporalio import activity

        if not activity.in_activity():
            yield
            return

        async def send_heartbeats() -> None:
            while True:
                await asyncio.sleep(15)
                activity.heartbeat(details)

        heartbeat_task = asyncio.create_task(send_heartbeats())
        try:
            yield
        finally:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task

    async def process_request(self, input_data: Any, user: str, task_id: str) -> Any:
        """Implement the business operation in a concrete service."""
        raise NotImplementedError
