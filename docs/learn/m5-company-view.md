# Milestone 5: the company view

How a company sees what it spends on Claude, and how to check that number against your own. Code:
`src/app/lib/admin/`, config: `src/app/config/admin/`, dashboard: `grafana/dashboards/company.json`.

## Why it matters

Milestones 1 to 4 answer "what did I spend?" from my own machine. A company asks a different question: "what did the
whole organization spend, per team and per person, and is it inside budget?" Nobody's laptop can answer that. The
answer comes from the bill, and the bill is what the Admin API reports.

Two skills come out of this milestone:

1. **FinOps for AI.** Read spend per team (chargeback), compare it with a budget, and project the month before it ends.
2. **Reconciliation.** Two systems that count the same thing never agree exactly. Knowing *why* they disagree, and
   being able to say so with a number, is what makes either of them trustworthy.

## The ideas

### The Admin API is the bill, not telemetry

Claude Code's OpenTelemetry export (milestone 2) is what the client *says* it used. The Admin API's Usage and Cost
endpoints are what Anthropic *billed*. They answer different questions:

| | OTel and transcripts | Admin API |
|---|---|---|
| Who it covers | One machine, one person | The whole Console organization |
| What it covers | Claude Code only | Every API key, every product |
| When it arrives | Seconds | Usually within 4 hours, up to 24 |
| What cost means | An estimate at list price | What the org is charged (after discounts) |
| Needs | Nothing | A Console org and an Admin key (`sk-ant-admin...`) |

My own Claude Code runs on a claude.ai subscription, so it never appears in a Console org. That is why the company
story runs on a mock, and the real org only gets a small spend I create on purpose.

### Usage and cost are two endpoints

`GET /v1/organizations/analytics/usage` returns tokens and requests. `GET /v1/organizations/analytics/cost` returns
money, as a decimal string **in US cents** (`"12345.678900"` is $123.46). Both need the beta header
`anthropic-beta: analytics-usage-cost-2026-08-24` and take the same query:

- `starting_at`, `ending_at`: at most 31 days per request (24 hours with 1-minute buckets).
- `time_bucket_width`: `1m`, `1h` or `1d`.
- `group_by[]`: up to 5 of `workspace_id`, `actor`, `model`, `product`, `speed`, `api_key_id` and more. Here:
  workspace, actor, model, product and speed (fast mode doubles the price, so the price check needs it).
- Paging: each answer has `has_more` and a `next_page` cursor that only works with the same other parameters.

### Workspaces are teams, actors are people or keys

A **workspace** is a folder for API keys and spend limits inside an org. The common pattern, and the one the mock
uses, is one workspace per team. An **actor** is who made the request: a `user_actor` (a person, for example using
Claude Code with a Console login) or an `api_actor` (an API key, usually software in production). **Product** says
through what: `claude_code` or `messages_api`.

That gives the three FinOps cuts: per team (workspace), per person (user actor) and per kind of use (product).

### Budgets and projection

The API has no budgets, so the mock serves them on a mock-only path, `/mock/budgets`. Budget against actual is simple
subtraction. The useful number is the **projection**: spend so far divided by the days covered, times the days in the
month. A team at 60% of budget on the 10th is projected to 180%, and that is the moment to act, not on the 31st.

### Reconciliation: give every gap a reason

Lay both sources side by side on a shared key (here: UTC day and model), and classify each row:

| Reason | What it means |
|---|---|
| match | Within $0.01 or 2% |
| not in the Admin API yet | Local only, and the day is not yet covered by `data_refreshed_at` |
| local only: not billed to this org | Local only on a day the API has finished: subscription use, or another org |
| Admin only | Billed, but no local record: another machine, a cloud session, or an API call outside Claude Code |
| same tokens, different cost | Token totals agree within 1%, money does not: my price table is stale, or a discount applies |
| tokens differ | Telemetry missed requests, or the two count tokens differently |

The order matters: lag is checked before "not billed", and tokens are compared only when both sides exist. Every rule
is a plain SQL `CASE`. No LLM is needed, because the presence, timing and token totals of the rows already decide each
case.

A second, cheaper check needs no local data at all: price the Admin API's own token counts with `prices.yaml` and
compare with its cost. A gap there is about prices only.

## How it is built here

```text
mock-admin-api  or  api.anthropic.com
        │  (same paths, headers, paging, errors)
        v
admin/client.py   read: /me, /workspaces, /mock/budgets, analytics/usage, analytics/cost
        │          31-day chunks, 1,000 rows a page, retries on 429 and 5xx
        v
admin/store.py    admin_meta, admin_workspaces, admin_actors, admin_usage, admin_cost
        │          then company_daily (usage + cost joined) and company_budgets (with projection)
        v
admin/reconcile.py  reconciliation (vs otel_events / transcript_messages), admin_price_check
        │
        v
Parquet copies in data/processed/dashboard/  ──>  Grafana "Token Ledger: company view"
```

Design choices worth knowing:

- **One client, two sources.** `connect("mock")` and `connect("real")` differ only in base URL and key. Code that
  works on the mock runs unchanged on the real API. That is the whole point of building the mock first.
- **No SDK.** Five GET endpoints are easier to understand with `urllib` than through a library: every header, cursor
  and retry is visible in one file.
- **Lenient parsing at this edge.** Config files use `Strict` models, so a typo fails. API answers use
  `extra="ignore"`, because Anthropic adding a field must not break the load.
- **Usage and cost are joined in SQL with `UNION ALL BY NAME` and a `GROUP BY`**, not a join on keys. A join on
  nullable keys (the default workspace's id is null) silently drops rows; a union and sum cannot.
- **Cents are converted with `Decimal`** and only turned into a float at the end, so six decimal places survive.
- **The key is a `SecretStr`** from `pydantic-settings`, read from the environment or `.env`. Its `repr` is `**********`,
  so a stray print or traceback cannot leak it.
- **No emails are stored.** The actor's name is enough for a dashboard; a test checks that no `@` reaches the tables.

## Try it

```bash
uv run mock-admin-api                       # terminal 1: the synthetic company "Fjord Analytics"
uv run ledger load-admin --since 2026-06-01 --until 2026-12-01
uv run ledger load-admin --since 2026-11-01 --until 2026-11-16   # half a month: watch Growth's projection
docker compose up -d                        # then open http://127.0.0.1:3000, dashboard "company view"
```

Things to look for:

1. In "Budget against actual", only Data Science in September and Growth in November go over. Those are the two
   spikes planted in `config/mock_admin/company.yaml`.
2. In "Price check", every row is `match`: the mock prices with the same `prices.yaml`. Change one rate in
   `prices.yaml`, rerun `load-admin`, and that model moves to "price table or discount".
3. In "Gap by reason", everything is "Admin only". The synthetic people are not me, so none of their spend exists in
   my local data. On the real org, my Console-key sessions should mostly be "match".

DuckDB shell, to poke at it directly:

```sql
SELECT team, month, cost_usd, budget_usd, projected_usd FROM company_budgets ORDER BY projected_share_of_budget DESC;
SELECT product, actor_type, sum(cost_usd) FROM company_daily GROUP BY ALL;
```

## Gotchas

- **Lag.** Data usually lands within 4 hours and can take 24. Today is always incomplete. The reconciliation uses
  `data_refreshed_at` to call a missing row "not landed yet" instead of "not billed".
- **UTC days.** Admin buckets are UTC days. A session at 00:30 in Copenhagen belongs to the previous UTC day, so always
  compare UTC to UTC.
- **Cents, not dollars.** Forgetting to divide by 100 makes everything 100 times too expensive.
- **The 31-day limit.** A six-month range is six requests per endpoint, plus paging inside each.
- **The real API refuses ranges before 2026-01-01 or older than 365 days.** The mock does not enforce this.
- **Subscription use never shows.** Claude Code on a claude.ai plan is not billed to a Console org. Use a Console API
  key for the sessions you want to reconcile.
- **Spend safety.** The real-org test is meant to cost $0 out of pocket: use only the monthly API credits that come
  with Max, no purchased credits and no auto-reload, so spend stops when the credits do.

## Check yourself

1. Why can OTel cost and Admin API cost differ even when every request was counted on both sides?
2. A team spent $600 of a $1,500 budget by the 8th of a 30-day month. What is its projection, and is it over?
3. A row is local only, dated yesterday, and `data_refreshed_at` is this morning. Which reason does it get, and why
   not "not landed yet"?
4. Why does `company_daily` use `UNION ALL BY NAME` and `GROUP BY` instead of a `FULL OUTER JOIN` on the group keys?
5. Why can reconciliation not go per Claude Code session, although the API has a `session_id` dimension?

Answers: (1) Discounts, a stale local price table, or a different long-context or fast-mode rate. (2) $600 / 8 x 30 =
$2,250, so 150% and over. (3) "Not billed": the API says it is complete past that day, so the gap is not lag. (4)
`workspace_id` (the default workspace) and `actor` (unattributed usage) can be null, and `NULL = NULL` is not true in a
join, so those rows would never meet. (5) That `session_id` belongs to Claude Managed Agents sessions, not Claude Code
sessions, so UTC day and model is the finest key both sides share.

## Read more

- Usage and Cost API: https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api
- Claude Code monitoring (OTel): https://code.claude.com/docs/en/monitoring-usage
- Admin API overview (workspaces, users, keys): https://platform.claude.com/docs/en/manage-claude/administration-api
- In this repo: `src/app/lib/mock_admin/` for how the mock answers, `NOTES.md` for what I do not trust yet.
