# OpenTelemetry

## Why it matters

OpenTelemetry (OTel) is the open standard for getting measurements out of running software. Claude Code speaks it
natively, and so do most of the observability tools a company runs (Datadog, Grafana, Honeycomb, Azure Monitor). Once
I understand the three signals, OTLP and the Collector, I can wire any OTel source to any backend, which is a skill
that transfers far beyond this project.

## The ideas

### Three signals

| Signal | Question it answers | Shape | Claude Code example |
|---|---|---|---|
| Metrics | How much, how often, over time? | A number with a timestamp and attributes, pre-aggregated | `claude_code.cost.usage` = 0.12 USD, model = opus |
| Logs (events) | What exactly happened, once? | One record per occurrence, with attributes | `api_request` with model, cost, duration, four token counts |
| Traces (spans) | How long did each step take, and what caused what? | Spans with start, end and a parent, forming a tree | `claude_code.interaction` > `claude_code.llm_request`, `claude_code.tool` > `claude_code.tool.execution` |

Metrics are cheap and good for dashboards over months. Events carry detail per occurrence. Traces show structure and
timing inside one request. Claude Code calls its log records "events"; in OTel terms they are logs with an
`event.name` attribute.

### Resource, scope, record

Every OTLP payload has the same three levels:

```text
ResourceMetrics / ResourceLogs / ResourceSpans
  resource.attributes     who sent it: service.name = claude-code, service.version, os.type, ...
  ScopeMetrics / ScopeLogs / ScopeSpans
    scope                 which library inside the sender: com.anthropic.claude_code.events
    metrics / logRecords / spans
      attributes          about this one record: session.id, model, tool_name, ...
```

A loader that flattens OTLP has to merge resource attributes and record attributes. Here, record attributes win when
the same key is on both.

### Attributes are the dimensions

Attributes are key-value pairs. They are how I slice a number: cost by `model`, by `session.id`, by `query_source`
(main conversation or subagent). Every Claude Code record carries `session.id`, and `prompt.id` ties together every
event caused by one prompt.

Attribute values are typed (`stringValue`, `intValue`, `doubleValue`, `boolValue`, arrays, maps). In OTLP JSON, 64-bit
integers are sent as strings (`"intValue": "10"`), because JSON numbers lose precision above 2^53. Claude Code also
sends many event numbers as strings (`"cost_usd": "0.031"`), which is why the loader casts in SQL.

### Counters: delta or cumulative

A counter such as cost can be sent two ways:

| | Point 1 | Point 2 | Point 3 | To get the total |
|---|---|---|---|---|
| Delta | 0.10 | 0.05 | 0.20 | Sum the points: 0.35 |
| Cumulative | 0.10 | 0.15 | 0.35 | Take the last point per series: 0.35 |

Summing cumulative points gives 0.60, which is wrong. The ledger asks Claude Code for delta
(`OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=delta`), stores the temporality on every point, and `load-otel`
warns if it ever sees a cumulative one. Gauges (such as active time) are a value at a moment and are never summed
across series blindly.

### OTLP

OTLP is the wire protocol. It runs over gRPC (port 4317) or HTTP (port 4318), with protobuf on the wire, and has an
official JSON mapping. The sender batches records and exports them every few seconds (Claude Code: metrics every 60
seconds by default, events every 5, per the
[monitoring docs](https://code.claude.com/docs/en/monitoring-usage), checked December 2026).

### The Collector

The OpenTelemetry Collector is a standalone program that sits between senders and backends. Its config is a set of
pipelines, one per signal:

```text
receivers  ->  processors  ->  exporters
(otlp)        (redact, filter,   (file, Prometheus,
               batch)             Datadog, ...)
```

Why put one in the middle instead of sending straight to a backend:

- **One place to change where data goes.** Senders always point at the Collector; changing the backend is a config
  change in one file.
- **Processing before storage.** Deleting sensitive attributes, dropping whole records, sampling, batching.
- **Buffering.** The backend can be down for a while.

The "contrib" distribution bundles the community receivers, processors and exporters, including the file exporter used
here.

## How it is built here

Milestone 2 uses all of this. In short: Claude Code exports OTLP over gRPC to `127.0.0.1:4317`, the Collector
redacts and writes one JSONL file per signal, and `ledger load-otel` flattens those files into three DuckDB tables.
[Milestone 2](m2-live-telemetry.md) walks through each step.

The OTLP shapes are modelled as Pydantic classes in [`telemetry/otlp.py`](../../src/app/lib/telemetry/otlp.py), one
class per level (`MetricsLine` > `ResourceMetrics` > `ScopeMetrics` > `Metric` > `Sum` > `NumberPoint`), with
`alias_generator=to_camel` so `scopeMetrics` in the JSON is `scope_metrics` in Python.

## Try it

Read one export line from the fixture and find each level:

```bash
head -n 1 tests/fixtures/otel/metrics.jsonl | uv run python -m json.tool
```

Then see the flattened result:

```sql
SELECT metric, temporality, token_type, sum(value) FROM otel_metrics GROUP BY ALL ORDER BY 1;
-- claude_code.token.usage  delta  cacheRead  40000.0
-- claude_code.token.usage  delta  input       1200.0
-- ...
SELECT name, parent_span_id IS NULL AS is_root, duration_ms, status FROM otel_spans;
```

## Gotchas

- **Metrics arrive late.** With the default 60-second export interval, a session that just ended may not show its last
  minute of metrics yet. Events arrive faster.
- **Summing cumulative counters.** Always check temporality before `sum(value)`.
- **Beta traces.** Claude Code's spans are a beta and their names or attributes may change.

## Check yourself

1. Which signal would answer "which tool was slowest inside this one prompt"?
   <details><summary>Answer</summary>Traces: spans give start, end and parent for each step.</details>
2. A counter sends 5, 8, 12 as cumulative points. What is the total, and what would `sum(value)` say?
   <details><summary>Answer</summary>12. Summing gives 25.</details>
3. Why route Claude Code through a Collector rather than writing a receiver in Python?
   <details><summary>Answer</summary>The Collector already speaks OTLP over gRPC and HTTP, batches, buffers and
   redacts, and switching backends later is a config change. A custom receiver would reimplement all of that.</details>
4. Where would `service.version` be found in an OTLP payload?
   <details><summary>Answer</summary>On the resource, because it describes the sender, not one record.</details>

## Read more

- [OTel signals](https://opentelemetry.io/docs/concepts/signals/).
- [OTLP specification](https://opentelemetry.io/docs/specs/otlp/), including the JSON mapping.
- [Metrics data model](https://opentelemetry.io/docs/specs/otel/metrics/data-model/), for temporality.
- [The Collector](https://opentelemetry.io/docs/collector/).
- [Claude Code monitoring](https://code.claude.com/docs/en/monitoring-usage): every metric, event and attribute Claude
  Code sends.
