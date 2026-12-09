"""Write what was read from the Admin API into DuckDB, and build the company tables the dashboard reads.

Every `admin_*` and `company_*` table is rebuilt each load, like the other loaders. Usage and cost come from two
endpoints; they are joined in SQL on the same day and group, so a row with cost but no usage (or the other way round)
is kept rather than dropped.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

import duckdb

from app.lib.admin.client import CompanyData, CostRow, Group, UsageRow
from app.lib.ledger.prices import PER_MILLION, PRICES, PriceTable, price_key
from app.lib.shared.tables import replace_table

_CENTS_PER_DOLLAR = 100
_GROUP_SCHEMA = "day DATE, workspace_id VARCHAR, actor_id VARCHAR, model VARCHAR, product VARCHAR, speed VARCHAR"
USAGE_SCHEMA = f"""
    {_GROUP_SCHEMA}, requests BIGINT, uncached_input_tokens BIGINT, cache_read_tokens BIGINT,
    cache_write_5m_tokens BIGINT, cache_write_1h_tokens BIGINT, output_tokens BIGINT, priced_usd DOUBLE
"""
COST_SCHEMA = f"{_GROUP_SCHEMA}, cost_usd DOUBLE, list_cost_usd DOUBLE"
WORKSPACES_SCHEMA = "workspace_id VARCHAR, team VARCHAR, monthly_budget_usd DOUBLE"
ACTORS_SCHEMA = "actor_id VARCHAR, actor_type VARCHAR, actor_name VARCHAR"
META_SCHEMA = """
    source VARCHAR, organization VARCHAR, since DATE, until DATE, refreshed_at TIMESTAMP, loaded_at TIMESTAMP
"""

# One row per day and group, with tokens and both costs side by side. A usage row and a cost row
# for the same group are summed into one; a null workspace is the organization's default workspace.
COMPANY_DAILY_SQL = """
CREATE OR REPLACE TABLE company_daily AS
WITH both_sides AS (
    SELECT * FROM admin_usage
    UNION ALL BY NAME
    SELECT * FROM admin_cost
)
SELECT
    b.day, b.workspace_id,
    CASE WHEN b.workspace_id IS NULL THEN 'Default workspace' ELSE coalesce(w.team, b.workspace_id) END AS team,
    b.actor_id, a.actor_type, coalesce(a.actor_name, b.actor_id) AS actor_name,
    b.model, b.product, b.speed,
    coalesce(sum(b.requests), 0)::BIGINT AS requests,
    coalesce(sum(b.uncached_input_tokens), 0)::BIGINT AS uncached_input_tokens,
    coalesce(sum(b.cache_read_tokens), 0)::BIGINT AS cache_read_tokens,
    coalesce(sum(b.cache_write_5m_tokens + b.cache_write_1h_tokens), 0)::BIGINT AS cache_write_tokens,
    coalesce(sum(b.output_tokens), 0)::BIGINT AS output_tokens,
    coalesce(sum(b.cost_usd), 0) AS cost_usd,
    sum(b.priced_usd) AS priced_usd
FROM both_sides b
LEFT JOIN admin_workspaces w USING (workspace_id)
LEFT JOIN admin_actors a USING (actor_id)
GROUP BY ALL
"""

# Budget against actual per team and month. A month the load only partly covers is projected to
# its end at the same daily rate, which is how a FinOps team spots an overrun before it happens.
COMPANY_BUDGETS_SQL = """
CREATE OR REPLACE TABLE company_budgets AS
WITH spend AS (
    SELECT date_trunc('month', day)::DATE AS month, workspace_id, team, sum(cost_usd) AS cost_usd
    FROM company_daily GROUP BY ALL
)
SELECT
    s.month, s.team, s.workspace_id, s.cost_usd, w.monthly_budget_usd AS budget_usd,
    datediff('day', s.month, (s.month + INTERVAL 1 MONTH)::DATE) AS days_in_month,
    datediff('day', greatest(s.month, m.since), least((s.month + INTERVAL 1 MONTH)::DATE, m.until, m.landed_until))
        AS days_covered,
    s.cost_usd * days_in_month / greatest(days_covered, 1) AS projected_usd,
    projected_usd / nullif(budget_usd, 0) AS projected_share_of_budget,
    coalesce(projected_usd > budget_usd, false) AS over_budget
FROM spend s
LEFT JOIN admin_workspaces w USING (workspace_id)
CROSS JOIN (
    -- Days after the API's last refresh have not landed, so they must not dilute the daily rate.
    SELECT since, until, coalesce(refreshed_at::DATE + 1, until) AS landed_until FROM admin_meta
) m
"""


def cents_to_usd(amount: str | None) -> float | None:
    """The API's cents string as dollars. Decimal keeps the six decimal places exact until the last step."""
    return None if amount is None else float(Decimal(amount) / _CENTS_PER_DOLLAR)


def priced_usd(row: UsageRow, table: PriceTable) -> float | None:
    """What the row's tokens cost at the ledger's own list prices, so price-table drift shows as a gap.

    Long-context rates are not applied: a daily row cannot tell which requests were long.
    """
    if row.group.model is None:
        return None
    key = price_key(row.group.model, table)
    if key is None:
        return None
    price, usage = table.models[key], row.usage
    dollars_per_million = (
        usage.uncached_input_tokens * price.input
        + usage.cache_read_input_tokens * price.cache_read
        + usage.cache_creation.ephemeral_5m_input_tokens * price.cache_write_5m
        + usage.cache_creation.ephemeral_1h_input_tokens * price.cache_write_1h
        + usage.output_tokens * price.output
    )
    multiplier = price.fast_multiplier if row.group.speed == "fast" else 1.0
    return dollars_per_million * multiplier / PER_MILLION


def _group_values(starting_at: datetime, group: Group) -> tuple[Any, ...]:
    actor_id = group.actor.id if group.actor else None
    return (starting_at.date(), group.workspace_id, actor_id, group.model, group.product, group.speed)


def _usage_rows(rows: list[UsageRow], table: PriceTable) -> list[tuple[Any, ...]]:
    return [
        (
            *_group_values(r.starting_at, r.group),
            r.usage.requests,
            r.usage.uncached_input_tokens,
            r.usage.cache_read_input_tokens,
            r.usage.cache_creation.ephemeral_5m_input_tokens,
            r.usage.cache_creation.ephemeral_1h_input_tokens,
            r.usage.output_tokens,
            priced_usd(r, table),
        )
        for r in rows
    ]


def _cost_rows(rows: list[CostRow]) -> list[tuple[Any, ...]]:
    return [
        (*_group_values(r.starting_at, r.group), cents_to_usd(r.cost.amount), cents_to_usd(r.cost.list_amount))
        for r in rows
    ]


def _actor_rows(data: CompanyData) -> list[tuple[Any, ...]]:
    """One row per actor seen. Emails are never kept: the name is enough to read the dashboard."""
    actors = {}
    rows: list[UsageRow | CostRow] = [*data.usage, *data.cost]
    for row in rows:
        actor = row.group.actor
        if actor is not None and actor.id is not None:
            actors[actor.id] = (actor.id, actor.type, actor.name)
    return sorted(actors.values())


def write_company(
    con: duckdb.DuckDBPyConnection, data: CompanyData, loaded_at: datetime, table: PriceTable = PRICES
) -> None:
    """Replace the admin and company tables with what was just read."""
    workspaces = [(w.id, w.name, data.budgets.get(w.id)) for w in data.workspaces]
    refreshed = data.refreshed_at.replace(tzinfo=None) if data.refreshed_at else None
    meta = [(data.source, data.organization.name, data.since, data.until, refreshed, loaded_at)]
    con.execute("BEGIN TRANSACTION")
    try:
        replace_table(con, "admin_meta", META_SCHEMA, meta)
        replace_table(con, "admin_workspaces", WORKSPACES_SCHEMA, workspaces)
        replace_table(con, "admin_actors", ACTORS_SCHEMA, _actor_rows(data))
        replace_table(con, "admin_usage", USAGE_SCHEMA, _usage_rows(data.usage, table))
        replace_table(con, "admin_cost", COST_SCHEMA, _cost_rows(data.cost))
        con.execute(COMPANY_DAILY_SQL)
        con.execute(COMPANY_BUDGETS_SQL)
    except Exception:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")
