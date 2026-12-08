"""Read the OTLP JSON lines the Collector's file exporter writes into flat metric points, events and spans.

Content never leaves this module: attributes named in the config are dropped, content-only
events are skipped, and span events (where tool output would live) are not read at all.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel

from app.lib.shared.settings import Strict, config_for

Signal = Literal["metrics", "logs", "traces"]
Scalar = str | int | float | bool | None
Kind = Literal["delta", "cumulative", "gauge"]


class OtlpConfig(Strict):
    """Which files hold each signal, and what is never stored."""

    files: dict[Signal, str]
    redacted_keys: list[str]
    dropped_events: list[str]


CONFIG = config_for(__name__, OtlpConfig)


# OTLP JSON is a published format, but exporters add fields between versions, so these models
# ignore unknown fields instead of refusing them like `Strict` does.
class _Otlp(BaseModel):
    model_config = ConfigDict(extra="ignore", alias_generator=to_camel, populate_by_name=True)


class AnyValue(_Otlp):
    """One attribute value. 64-bit integers arrive as strings, which pydantic turns into ints."""

    string_value: str | None = None
    int_value: int | None = None
    double_value: float | None = None
    bool_value: bool | None = None
    # Lists and maps are rare here (`workspace.host_paths`) and kept as their JSON text.
    array_value: Any = None
    kvlist_value: Any = None


class KeyValue(_Otlp):
    """One attribute."""

    key: str
    value: AnyValue = Field(default_factory=AnyValue)


class Resource(_Otlp):
    """What sent the data. Claude Code puts most of its attributes on each record instead."""

    attributes: list[KeyValue] = []


class NumberPoint(_Otlp):
    """One value of a sum or gauge."""

    attributes: list[KeyValue] = []
    start_time_unix_nano: int = 0
    time_unix_nano: int = 0
    as_double: float | None = None
    as_int: int | None = None


class Sum(_Otlp):
    """A counter. Temporality 1 is delta (each point is an increase), 2 is cumulative."""

    data_points: list[NumberPoint] = []
    aggregation_temporality: int = 0


class Gauge(_Otlp):
    """A value at a moment."""

    data_points: list[NumberPoint] = []


class Metric(_Otlp):
    """One metric. Histograms and summaries are not read: Claude Code sends neither."""

    name: str
    unit: str = ""
    sum: Sum | None = None
    gauge: Gauge | None = None


class ScopeMetrics(_Otlp):
    """Metrics from one instrumentation scope."""

    metrics: list[Metric] = []


class ResourceMetrics(_Otlp):
    """Metrics from one resource."""

    resource: Resource = Field(default_factory=Resource)
    scope_metrics: list[ScopeMetrics] = []


class MetricsLine(_Otlp):
    """One line of the metrics file: one export."""

    resource_metrics: list[ResourceMetrics] = []


class LogRecord(_Otlp):
    """One event. Its name is the `event.name` attribute, with the OTLP field as fallback."""

    time_unix_nano: int = 0
    observed_time_unix_nano: int = 0
    event_name: str | None = None
    attributes: list[KeyValue] = []


class ScopeLogs(_Otlp):
    """Events from one instrumentation scope."""

    log_records: list[LogRecord] = []


class ResourceLogs(_Otlp):
    """Events from one resource."""

    resource: Resource = Field(default_factory=Resource)
    scope_logs: list[ScopeLogs] = []


class LogsLine(_Otlp):
    """One line of the logs file: one export."""

    resource_logs: list[ResourceLogs] = []


class Status(_Otlp):
    """Span status: 0 unset, 1 ok, 2 error."""

    code: int = 0


class Span(_Otlp):
    """One span. Its `events` are never declared, so tool output in them is never read."""

    trace_id: str
    span_id: str
    parent_span_id: str = ""
    name: str
    start_time_unix_nano: int = 0
    end_time_unix_nano: int = 0
    attributes: list[KeyValue] = []
    status: Status = Field(default_factory=Status)


class ScopeSpans(_Otlp):
    """Spans from one instrumentation scope."""

    spans: list[Span] = []


class ResourceSpans(_Otlp):
    """Spans from one resource."""

    resource: Resource = Field(default_factory=Resource)
    scope_spans: list[ScopeSpans] = []


class TracesLine(_Otlp):
    """One line of the traces file: one export."""

    resource_spans: list[ResourceSpans] = []


@dataclass(frozen=True, slots=True)
class MetricPoint:
    """One metric value with its attributes, already redacted."""

    ts: datetime
    start_ts: datetime | None
    metric: str
    unit: str
    temporality: Kind
    value: float
    attributes: dict[str, Scalar]


@dataclass(frozen=True, slots=True)
class Event:
    """One Claude Code event (`api_request`, `tool_result`, ...) with its attributes, already redacted."""

    ts: datetime
    name: str
    attributes: dict[str, Scalar]


@dataclass(frozen=True, slots=True)
class SpanRecord:
    """One trace span with its attributes, already redacted."""

    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    start_ts: datetime
    end_ts: datetime
    status: Literal["unset", "ok", "error"]
    attributes: dict[str, Scalar]


@dataclass(slots=True)
class Telemetry:
    """Everything read from one folder of Collector output, with counts of what was left out."""

    metric_points: list[MetricPoint] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    spans: list[SpanRecord] = field(default_factory=list)
    files: int = 0
    lines: int = 0
    bad_lines: int = 0
    redacted_attributes: int = 0
    dropped_events: int = 0


def _from_nanos(nanos: int) -> datetime:
    """Naive UTC, like every timestamp in the ledger."""
    return datetime.fromtimestamp(nanos / 1e9, UTC).replace(tzinfo=None)


def _scrub(nested: object) -> object:
    """Drop redacted keys at every depth of an OTLP array or map, so content cannot hide one level down."""
    if isinstance(nested, list):
        return [_scrub(item) for item in nested]
    if isinstance(nested, dict):
        if nested.get("key") in CONFIG.redacted_keys:
            return None
        return {key: _scrub(value) for key, value in nested.items()}
    return nested


def _plain(value: AnyValue) -> Scalar:
    for scalar in (value.string_value, value.bool_value, value.int_value, value.double_value):
        if scalar is not None:
            return scalar
    nested = value.array_value if value.array_value is not None else value.kvlist_value
    return None if nested is None else json.dumps(_scrub(nested), sort_keys=True)


def _attributes(telemetry: Telemetry, *groups: list[KeyValue]) -> dict[str, Scalar]:
    """Merge attribute lists, later ones winning, and drop the redacted keys."""
    merged: dict[str, Scalar] = {}
    for group in groups:
        for pair in group:
            if pair.key in CONFIG.redacted_keys:
                telemetry.redacted_attributes += 1
            else:
                merged[pair.key] = _plain(pair.value)
    return merged


_TEMPORALITY: dict[int, Kind] = {1: "delta", 2: "cumulative"}


def _points(metric: Metric) -> tuple[list[NumberPoint], Kind | None]:
    """A metric's points and how to read them. A sum with no temporality cannot be read, so it gets None."""
    if metric.sum is not None:
        return metric.sum.data_points, _TEMPORALITY.get(metric.sum.aggregation_temporality)
    if metric.gauge is not None:
        return metric.gauge.data_points, "gauge"
    return [], None


def _read_metrics(line: MetricsLine, telemetry: Telemetry) -> None:
    for resource in line.resource_metrics:
        for metric in (metric for scope in resource.scope_metrics for metric in scope.metrics):
            points, kind = _points(metric)
            if kind is None:
                continue
            for point in points:
                value = point.as_double if point.as_double is not None else point.as_int
                if value is None:
                    continue
                telemetry.metric_points.append(
                    MetricPoint(
                        ts=_from_nanos(point.time_unix_nano),
                        start_ts=_from_nanos(point.start_time_unix_nano) if point.start_time_unix_nano else None,
                        metric=metric.name,
                        unit=metric.unit,
                        temporality=kind,
                        value=float(value),
                        attributes=_attributes(telemetry, resource.resource.attributes, point.attributes),
                    )
                )


def _event_name(record: LogRecord) -> str | None:
    for pair in record.attributes:
        if pair.key == "event.name" and pair.value.string_value:
            return pair.value.string_value
    return record.event_name


def _read_logs(line: LogsLine, telemetry: Telemetry) -> None:
    for resource in line.resource_logs:
        for scope in resource.scope_logs:
            for record in scope.log_records:
                name = _event_name(record)
                if name is None:
                    continue
                if name in CONFIG.dropped_events:
                    telemetry.dropped_events += 1
                    continue
                attributes = _attributes(telemetry, resource.resource.attributes, record.attributes)
                attributes.pop("event.name", None)
                ts = _from_nanos(record.time_unix_nano or record.observed_time_unix_nano)
                telemetry.events.append(Event(ts=ts, name=name, attributes=attributes))


_STATUS: dict[int, Literal["unset", "ok", "error"]] = {1: "ok", 2: "error"}


def _read_traces(line: TracesLine, telemetry: Telemetry) -> None:
    for resource in line.resource_spans:
        for scope in resource.scope_spans:
            for span in scope.spans:
                telemetry.spans.append(
                    SpanRecord(
                        trace_id=span.trace_id,
                        span_id=span.span_id,
                        parent_span_id=span.parent_span_id or None,
                        name=span.name,
                        start_ts=_from_nanos(span.start_time_unix_nano),
                        end_ts=_from_nanos(span.end_time_unix_nano),
                        status=_STATUS.get(span.status.code, "unset"),
                        attributes=_attributes(telemetry, resource.resource.attributes, span.attributes),
                    )
                )


def read_lines(signal: Signal, lines: Iterable[str], telemetry: Telemetry) -> None:
    """Add every export in `lines` to `telemetry`, counting lines that are not a valid export.

    The Collector can be stopped halfway through a line, so a bad line is counted, not fatal.
    """
    for text in lines:
        if not text.strip():
            continue
        telemetry.lines += 1
        try:
            if signal == "metrics":
                _read_metrics(MetricsLine.model_validate_json(text), telemetry)
            elif signal == "logs":
                _read_logs(LogsLine.model_validate_json(text), telemetry)
            else:
                _read_traces(TracesLine.model_validate_json(text), telemetry)
        except (ValidationError, ValueError, OverflowError, OSError):
            # A timestamp outside what datetime holds raises one of the last three.
            telemetry.bad_lines += 1


def signal_files(source: Path, signal: Signal) -> list[Path]:
    """The Collector's files for one signal, the live one and any rotated ones, in name order."""
    return sorted(path for path in source.glob(CONFIG.files[signal]) if path.is_file())


def read_telemetry(source: Path) -> Telemetry:
    """Read every metrics, logs and traces file the Collector wrote under `source`."""
    telemetry = Telemetry()
    for signal in CONFIG.files:
        for path in signal_files(source, signal):
            telemetry.files += 1
            with path.open(encoding="utf-8", errors="replace") as file:
                read_lines(signal, file, telemetry)
    return telemetry
