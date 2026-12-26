"""Live traffic as OpenTelemetry traces, so real chats can be monitored (EvalForge, or any OTLP backend).

Each chat with an agent that has tracing switched on becomes one trace:

    agentforge.chat            the question, the answer, agent id/name/version, citations
      ├─ chat <model>          one per model call: GenAI semantic conventions (model, token usage)
      └─ execute_tool <name>   one per tool call: arguments and result

Attributes follow the OpenTelemetry GenAI conventions (gen_ai.*) plus OpenInference's input.value/output.value,
which EvalForge (and Phoenix, Langfuse, ...) read. Spans are exported in the background (BatchSpanProcessor), so a
slow or missing collector never slows a chat down.

Tracing is opt-in per agent: chats can contain personal data, and nothing leaves the server unless the agent's owner
turned it on and the operator configured an endpoint (AGENTFORGE_OTLP_ENDPOINT, or EVALFORGE_URL + /v1/traces).
Test runs are not live traffic: they never go through this module (they reach EvalForge as experiments instead).

opentelemetry-sdk is optional: without it (e.g. in an exported agent that doesn't install it) everything here is a
no-op.
"""

import json
import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_active: ContextVar[bool] = ContextVar("agentforge_trace_active", default=False)
_lock = threading.Lock()
_tracer = None
_provider = None
MAX_ATTR = 8000  # characters per text attribute: enough for an answer, not a whole document dump


_SECRETS = __import__("re").compile(r"\b(org_[A-Za-z0-9]{8,}|gsk_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,})")


def redact(text):
    """Provider error messages can carry account identifiers (Groq puts the organization id in every 429) or, in
    misconfigured setups, key fragments. Strip them before an error is stored or uploaded."""
    return _SECRETS.sub(lambda m: m.group(0)[:4] + "…", text) if isinstance(text, str) else text


def endpoint() -> str:
    explicit = os.getenv("AGENTFORGE_OTLP_ENDPOINT", "").strip()
    if explicit:
        return explicit
    ef = os.getenv("EVALFORGE_URL", "").strip().rstrip("/")
    return f"{ef}/v1/traces" if ef else ""


def available() -> bool:
    if not endpoint():
        return False
    try:
        import opentelemetry.sdk.trace  # noqa: F401
    except ImportError:
        return False
    return True


def _text(v: Any) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return s if len(s) <= MAX_ATTR else s[:MAX_ATTR] + "…[truncated]"


def get_tracer():
    """The tracer, created on first use. Tests call use_exporter() first to capture spans in memory."""
    global _tracer, _provider
    with _lock:
        if _tracer is None:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            _install(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint(), timeout=5)))
        return _tracer


def _install(processor) -> None:
    global _tracer, _provider
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider

    _provider = TracerProvider(resource=Resource.create({"service.name": "agentforge"}))
    _provider.add_span_processor(processor)
    _tracer = _provider.get_tracer("agentforge")  # our own provider: never touches a global one the host app set


def use_exporter(exporter) -> None:
    """Send spans to `exporter` synchronously (tests: InMemorySpanExporter)."""
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    with _lock:
        _install(SimpleSpanProcessor(exporter))


def flush() -> None:
    if _provider is not None:
        _provider.force_flush(5000)


def shutdown() -> None:
    if _provider is not None:
        _provider.shutdown()


class _SpanAdapter:
    """The small interface runtime.span() callers use (output, set_usage), written onto an OTel span."""

    def __init__(self, span, kind: str):
        self._span, self._kind = span, kind

    @property
    def output(self):
        return None

    @output.setter
    def output(self, value):
        if value is not None:
            self._span.set_attribute("output.value", _text(value))

    def set_usage(self, tokens_in: int = 0, tokens_out: int = 0, *_a, **_k) -> None:
        self._span.set_attribute("gen_ai.usage.input_tokens", int(tokens_in or 0))
        self._span.set_attribute("gen_ai.usage.output_tokens", int(tokens_out or 0))

    def set(self, key: str, value) -> None:
        if value is None:
            return
        if isinstance(value, (list, tuple)) and all(isinstance(x, str) for x in value):
            value = [x[:500] for x in value[:50]]  # OTel attributes can be string arrays
        elif not isinstance(value, (str, bool, int, float)):
            value = _text(value)
        self._span.set_attribute(key, value)

    @property
    def trace_id(self) -> str:
        return format(self._span.get_span_context().trace_id, "032x")


def active() -> bool:
    return _active.get()


@contextmanager
def child_span(name: str, kind: str = "span", model: str | None = None, input=None):
    """A span inside the current chat trace (runtime.span() routes here while a chat is being traced)."""
    from opentelemetry.trace import Status, StatusCode

    attrs: dict[str, Any] = {}
    if kind == "llm":
        name = f"chat {model}" if model else "chat"
        attrs.update({"gen_ai.operation.name": "chat", "openinference.span.kind": "LLM"})
        if model:
            attrs["gen_ai.request.model"] = model
    elif kind == "tool":
        tool = name.removeprefix("tool.")
        name = f"execute_tool {tool}"
        attrs.update({"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": tool, "openinference.span.kind": "TOOL"})
    if input is not None:
        attrs["input.value"] = _text(input)
    with get_tracer().start_as_current_span(name, attributes=attrs, record_exception=False,
                                            set_status_on_exception=False) as s:
        try:
            yield _SpanAdapter(s, kind)
        except BaseException as e:
            s.set_status(Status(StatusCode.ERROR, redact(f"{type(e).__name__}: {e}")[:500]))
            raise


@contextmanager
def chat_trace(enabled: bool, agent_id: int, agent_name: str, version: int, kind: str, model: str, message: str,
               instance: str = ""):
    """Wrap one chat. Yields a span adapter (with .trace_id), or None when this chat is not traced."""
    if not (enabled and available()):
        yield None
        return
    from opentelemetry.trace import Status, StatusCode

    attrs = {"openinference.span.kind": "AGENT", "gen_ai.operation.name": "invoke_agent",
             "gen_ai.agent.id": str(agent_id), "gen_ai.agent.name": agent_name,
             "agentforge.agent.id": agent_id, "agentforge.agent.name": agent_name, "agentforge.agent.version": version,
             "agentforge.agent.kind": kind, "agentforge.model": model, "agentforge.instance": instance,
             "input.value": _text(message)}
    token = _active.set(True)
    try:
        with get_tracer().start_as_current_span("agentforge.chat", attributes=attrs, record_exception=False,
                                                set_status_on_exception=False) as s:
            try:
                yield _SpanAdapter(s, "span")
            except BaseException as e:
                s.set_status(Status(StatusCode.ERROR, redact(f"{type(e).__name__}: {e}")[:500]))
                raise
    finally:
        _active.reset(token)
