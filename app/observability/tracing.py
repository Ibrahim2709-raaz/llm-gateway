from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter
from uuid import uuid4

from opentelemetry import trace
from opentelemetry.trace import Span


@dataclass(frozen=True, slots=True)
class TraceContext:
    trace_id: str
    span_id: str
    traceparent: str


def parse_or_create_trace_context(traceparent: str | None) -> TraceContext:
    if traceparent:
        parts = traceparent.strip().split("-")
        if len(parts) == 4 and len(parts[1]) == 32 and len(parts[2]) == 16:
            return TraceContext(
                trace_id=parts[1],
                span_id=parts[2],
                traceparent=traceparent.strip(),
            )
    trace_id = uuid4().hex
    span_id = uuid4().hex[:16]
    return TraceContext(
        trace_id=trace_id,
        span_id=span_id,
        traceparent=f"00-{trace_id}-{span_id}-01",
    )


@contextmanager
def gateway_span(
    name: str,
    *,
    attributes: dict[str, str | int | float | bool] | None = None,
) -> Iterator[tuple[Span, float]]:
    tracer = trace.get_tracer("inferdispatch.gateway")
    start = perf_counter()
    with tracer.start_as_current_span(name) as span:
        if attributes:
            for key, value in attributes.items():
                span.set_attribute(key, value)
        yield span, start
