# Learn Token Ledger

Lessons for coming back to this project after months away and understanding it in depth: what each part does, why
it is built that way, and the ideas underneath it. The spec ([docs/spec.md](../spec.md)) says what the project is
for. `NOTES.md` lists the decisions one line each. These lessons explain them.

Setting up from scratch comes first: [quick start](../setup/quickstart.md) and [every tool explained](../setup/tools.md).

Each lesson takes 15 to 30 minutes, ends with a few commands to run and questions to check yourself, and points at
the code by file name.

## Reading order

Start with the big picture, then read the concept lessons before the milestone that uses them.

| # | Lesson | What you learn | Spec learning goal |
|---|---|---|---|
| 1 | [The big picture](00-big-picture.md) | The three questions, the data flow from Claude Code to Grafana, and a tour of the repo | All |
| 2 | [LLM token economics](01-llm-token-economics.md) | The four token types, prompt caching, how one API call is priced, why the same task can cost 10 times more | LLM economics |
| 3 | [Milestone 1: the backfill](m1-backfill.md) | Reading Claude Code transcripts into a cost ledger without storing any content | LLM economics, agent behaviour |
| 4 | [DuckDB as the ledger](02-duckdb.md) | Why one DuckDB file, how tables are rebuilt, the single-writer rule | Storage |
| 5 | [OpenTelemetry](03-opentelemetry.md) | Metrics, logs (events) and traces, OTLP, resources and attributes, temporality, the Collector | OpenTelemetry |
| 6 | [Milestone 2: live telemetry and Grafana](m2-live-telemetry.md) | Turning Claude Code's export on, the Collector pipeline, three layers of redaction, loading into DuckDB, the dashboard | OpenTelemetry |
| 7 | [Agent behaviour](04-agent-behaviour.md) | What a coding agent does tool by tool, how to see it in the ledger, and how rules and hooks change it | Agent behaviour |
| 8 | [Milestone 3: waste and the weekly report](m3-waste-and-report.md) | Rule-based waste detection, the weekly report, budget alerts | Agent behaviour, FinOps |
| 9 | [Milestone 4: cost per PR](m4-cost-per-pr.md) | Linking sessions to pull requests, cost per unit of work, a quality signal | FinOps, experiment design |
| 10 | [Milestone 5: the company view](m5-company-view.md) | The Admin API, a mock company, budgets per team, reconciling two sources | FinOps for AI |

Lessons 8 to 10 are written with their milestones. A link that does not work yet means that milestone has not
landed on `main`.

## Glossary

| Term | Meaning here |
|---|---|
| API call | One request to the model and its response. The unit that has a price. |
| Session | One Claude Code conversation, with its own `session.id`. Holds many API calls. |
| Input tokens | Prompt tokens that were neither read from nor written to the cache. Full price. |
| Cache read | Prompt tokens served from the prompt cache. About 0.1 times the input price, less on some models. |
| Cache write | Prompt tokens stored in the cache for later calls. 1.25 times input for 5 minutes, 2 times for 1 hour. |
| Output tokens | Tokens the model wrote. The most expensive kind, 5 times input on every model in the price table. |
| API-equivalent cost | What the work would cost at API list price. On a subscription it is not what was paid. |
| OTLP | The OpenTelemetry Protocol: how telemetry is sent, over gRPC (port 4317) or HTTP (port 4318). |
| Collector | The OpenTelemetry Collector, a program that receives OTLP, processes it and exports it somewhere. |
| Signal | One of the three OTel data types: metrics, logs (events), traces (spans). |
| Delta / cumulative | Two ways to send a counter: the increase since the last point, or the running total. |
| Ledger | `data/processed/ledger.duckdb`, the one database every command reads or rebuilds. |

## Writing the next lesson

[lesson-guide.md](lesson-guide.md) has the file names, the section layout and the rules. Read it before adding a
lesson.
