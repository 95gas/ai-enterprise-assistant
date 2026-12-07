import logging
import os
import time
from contextlib import contextmanager
from functools import wraps

_telemetry_state = None
_fastapi_tracer_provider = None
GENERAL_CHAT_ORCHESTRATOR = "General"
_PROVIDER_LABELS = {"azure", "openai", "openrouter", "google", "huggingface"}


class ChatTelemetry:
    def __init__(self, tracer, meter) -> None:
        """Initialize the ChatTelemetry instance."""
        self.tracer = tracer
        self._latency = meter.create_histogram(
            "ask.chat.duration",
            unit="s",
            description="End-to-end chat generation latency",
        )
        self._tokens = meter.create_counter(
            "ask.llm.tokens",
            unit="token",
            description="LLM token usage by direction",
        )
        self._requests = meter.create_counter(
            "ask.chat.requests",
            unit="request",
            description="Number of completed chat request attempts",
        )
        self._errors = meter.create_counter(
            "ask.chat.errors",
            unit="request",
            description="Number of failed chat request attempts",
        )

    @contextmanager
    def chat_turn(self, workflow: str, provider: str):
        """Record metrics and traces for a chat turn."""
        started = time.perf_counter()
        attributes = {"workflow": workflow, "provider": provider}
        self._requests.add(1, attributes)
        with self.tracer.start_as_current_span("chat.turn") as span:
            span.set_attribute("chat.workflow", workflow)
            span.set_attribute("llm.provider", provider)
            try:
                yield
            except Exception as exc:
                from opentelemetry.trace import Status, StatusCode

                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                self._errors.add(1, attributes)
                raise
            finally:
                self._latency.record(time.perf_counter() - started, attributes)

    def record_tokens(
        self, input_tokens: int, output_tokens: int, workflow: str
    ) -> None:
        """Record tokens."""
        attributes = {"workflow": workflow}
        if input_tokens > 0:
            self._tokens.add(input_tokens, {**attributes, "direction": "input"})
        if output_tokens > 0:
            self._tokens.add(output_tokens, {**attributes, "direction": "output"})


def configure_telemetry(app):
    """Set up opt-in OTLP traces/logs and a Prometheus scrape endpoint."""
    global _telemetry_state
    enabled = os.getenv("OTEL_ENABLED", "false").strip().lower() in {"1", "true", "yes"}
    if not enabled:
        app.extensions["telemetry"] = None
        return None

    if _telemetry_state is not None:
        _instrument_app(app, _telemetry_state["registry"])
        app.extensions["telemetry"] = _telemetry_state["telemetry"]
        return _telemetry_state["telemetry"]

    from opentelemetry import metrics, trace
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.exporter.prometheus import PrometheusMetricReader
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from prometheus_client import REGISTRY

    resource = Resource.create(
        {
            "service.name": os.getenv("OTEL_SERVICE_NAME", "ask-server"),
            "deployment.environment": os.getenv(
                "OTEL_DEPLOYMENT_ENVIRONMENT", "development"
            ),
        }
    )
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True))
    )
    trace.set_tracer_provider(tracer_provider)

    prometheus_registry = REGISTRY
    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[PrometheusMetricReader()],
    )
    metrics.set_meter_provider(meter_provider)

    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(
        BatchLogRecordProcessor(OTLPLogExporter(endpoint=endpoint, insecure=True))
    )
    set_logger_provider(logger_provider)
    otel_logger = logging.getLogger("ask.telemetry")
    otel_logger.propagate = False
    otel_logger.setLevel(logging.DEBUG)
    otel_logger.addHandler(LoggingHandler(logger_provider=logger_provider))

    _instrument_app(app, prometheus_registry)
    telemetry = ChatTelemetry(
        tracer=trace.get_tracer("ask.chat"),
        meter=metrics.get_meter("ask.chat"),
    )
    _telemetry_state = {
        "registry": prometheus_registry,
        "telemetry": telemetry,
    }
    app.extensions["telemetry"] = telemetry
    return telemetry


def configure_fastapi_metrics(app, service_name, *, trace_requests=False):
    """Expose FastAPI metrics and optionally export sanitized request spans."""
    from fastapi.responses import Response
    from prometheus_client import (
        CONTENT_TYPE_LATEST,
        CollectorRegistry,
        Counter,
        GCCollector,
        Histogram,
        PlatformCollector,
        ProcessCollector,
        generate_latest,
    )

    registry = CollectorRegistry()
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)
    requests = Counter(
        "http_server_requests_total",
        "HTTP requests served by the application",
        ["service", "method", "route", "status"],
        registry=registry,
    )
    duration = Histogram(
        "http_server_request_duration_seconds",
        "HTTP request duration in seconds",
        ["service", "method", "route"],
        registry=registry,
    )

    @app.middleware("http")
    async def record_http_metrics(request, call_next):
        """Record http metrics."""
        started = time.perf_counter()
        method = request.method
        try:
            response = await call_next(request)
        except Exception:
            route = request.scope.get("route")
            route_name = getattr(route, "path", "unmatched")
            requests.labels(service_name, method, route_name, "500").inc()
            duration.labels(service_name, method, route_name).observe(
                time.perf_counter() - started
            )
            raise

        route = request.scope.get("route")
        route_name = getattr(route, "path", "unmatched")
        requests.labels(
            service_name, method, route_name, str(response.status_code)
        ).inc()
        duration.labels(service_name, method, route_name).observe(
            time.perf_counter() - started
        )
        return response

    async def metrics_response():
        """Return the telemetry metrics response."""
        return Response(
            content=generate_latest(registry),
            media_type=CONTENT_TYPE_LATEST,
        )

    app.add_api_route(
        "/metrics",
        metrics_response,
        methods=["GET"],
        include_in_schema=False,
        name="prometheus_metrics",
    )
    if trace_requests:
        tracer = _configure_fastapi_tracing(service_name)
        if tracer is not None:
            app.add_middleware(_FastAPITracingMiddleware, tracer=tracer)
    return registry


def _configure_fastapi_tracing(service_name):
    """Set up one OTLP tracer provider when tracing is enabled for this service."""
    global _fastapi_tracer_provider
    if os.getenv("OTEL_ENABLED", "false").strip().lower() not in {"1", "true", "yes"}:
        return None

    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    if _fastapi_tracer_provider is None:
        endpoint = os.getenv(
            "OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317"
        )
        provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": service_name,
                    "deployment.environment": os.getenv(
                        "OTEL_DEPLOYMENT_ENVIRONMENT", "development"
                    ),
                }
            )
        )
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True))
        )
        trace.set_tracer_provider(provider)
        _fastapi_tracer_provider = provider
    return trace.get_tracer(f"ask.{service_name}")


def _safe_fastapi_path(scope):
    """Return a route template or a path with sensitive resource IDs removed."""
    route = scope.get("route")
    route_path = getattr(route, "path", None)
    if route_path:
        return route_path

    segments = str(scope.get("path", "")).split("/")
    sensitive_resources = {"chats", "documents", "approvals", "users"}
    for index in range(1, len(segments)):
        if segments[index - 1] in sensitive_resources and segments[index]:
            segments[index] = "{id}"
    return "/".join(segments)


class _FastAPITracingMiddleware:
    """Trace the full ASGI response, including streamed chat generation."""

    def __init__(self, app, tracer):
        self.app = app
        self.tracer = tracer

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", ""))
        path = _safe_fastapi_path(scope)
        with self.tracer.start_as_current_span(
            f"{method} {path}",
            attributes={
                "http.request.method": method,
                "http.route": path,
                "url.path": path,
            },
        ) as span:
            async def send_with_status(message):
                if message.get("type") == "http.response.start":
                    status = int(message.get("status", 0))
                    span.set_attribute("http.response.status_code", status)
                    route_path = _safe_fastapi_path(scope)
                    span.set_attribute("http.route", route_path)
                    span.set_attribute("url.path", route_path)
                    span.update_name(f"{method} {route_path}")
                await send(message)

            try:
                await self.app(scope, receive, send_with_status)
            except Exception as exc:
                from opentelemetry.trace import Status, StatusCode

                # Exception messages can contain user prompts or tool arguments;
                # retain only the safe exception class in telemetry.
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                raise


def _instrument_app(app, prometheus_registry):
    """Instrument the Flask app with telemetry hooks."""
    from flask import Response
    from opentelemetry.instrumentation.flask import FlaskInstrumentor
    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

    FlaskInstrumentor().instrument_app(app, request_hook=_scrub_http_request)
    app.add_url_rule(
        "/metrics",
        "prometheus_metrics",
        lambda: Response(
            generate_latest(prometheus_registry),
            content_type=CONTENT_TYPE_LATEST,
        ),
        methods=["GET"],
    )


def _scrub_http_request(span, environ):
    """Scrub http request."""
    path = environ.get("PATH_INFO", "")
    segments = path.split("/")
    sensitive_resources = {"chats", "documents", "approvals", "users"}
    for index in range(1, len(segments)):
        if segments[index - 1] in sensitive_resources and segments[index]:
            segments[index] = "{id}"
    safe_path = "/".join(segments)
    scheme = environ.get("wsgi.url_scheme", "http")
    host = environ.get("HTTP_HOST", environ.get("SERVER_NAME", "localhost"))
    safe_url = f"{scheme}://{host}{safe_path}"
    span.set_attribute("url.path", safe_path)
    span.set_attribute("url.full", safe_url)
    span.set_attribute("http.url", safe_url)
    span.set_attribute("http.target", safe_path)
    span.set_attribute("url.query", "")


def trace_chat_turn(function):
    """Trace a chat turn with telemetry."""

    @wraps(function)
    async def wrapper(chat_id, current_user, request_data, *args, **kwargs):
        """Invoke the wrapped function with the configured behavior."""
        from flask import current_app

        telemetry = current_app.extensions.get("telemetry")
        if telemetry is None:
            return await function(chat_id, current_user, request_data, *args, **kwargs)
        requested_provider = (
            request_data.get("provider") if isinstance(request_data, dict) else None
        )
        with telemetry.chat_turn(
            workflow=GENERAL_CHAT_ORCHESTRATOR,
            provider=requested_provider
            if requested_provider in _PROVIDER_LABELS
            else "unknown",
        ):
            return await function(chat_id, current_user, request_data, *args, **kwargs)

    return wrapper


def trace_rag_retrieval(function):
    """Trace retrieval operations with telemetry."""

    @wraps(function)
    async def wrapper(*args, **kwargs):
        """Invoke the wrapped function with the configured behavior."""
        from opentelemetry import metrics, trace
        from opentelemetry.trace import Status, StatusCode

        tracer = trace.get_tracer("ask.rag")
        meter = metrics.get_meter("ask.rag")
        duration = meter.create_histogram(
            "ask.rag.duration",
            unit="s",
            description="RAG retrieval latency",
        )
        results = meter.create_histogram(
            "ask.rag.results",
            unit="{result}",
            description="Number of chunks returned by RAG retrieval",
        )
        started = time.perf_counter()
        with tracer.start_as_current_span("rag.retrieve") as span:
            try:
                nodes = await function(*args, **kwargs)
            except Exception as exc:
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                duration.record(time.perf_counter() - started)
                results.record(0, {"outcome": "error"})
                raise
            span.set_attribute("rag.result_count", len(nodes))
            duration.record(time.perf_counter() - started)
            results.record(
                len(nodes),
                {
                    "outcome": "empty" if not nodes else "found",
                },
            )
            return nodes

    return wrapper
