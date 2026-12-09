"""Put the Admin API's numbers next to my own and give every gap a reason.

Two checks, both rebuilt from the ledger tables:

- `reconciliation`: Claude Code cost per day and model from the Admin API against OTel and the transcripts. On the
  real Console org this is what shows whether local telemetry and the bill agree.
- `admin_price_check`: the Admin API's cost against its own tokens priced with `prices.yaml`. A gap means my price
  table is out of date, or the org has a discount.

The reason rules are plain SQL in a fixed order: a judgement call is never needed, because every gap has a cause
that the presence, timing or token count of the rows already tells.
"""

from __future__ import annotations

from dataclasses import dataclass

import duckdb

from app.lib.shared.settings import Strict, config_for


class ReconcileConfig(Strict):
    """When two numbers count as the same."""

    tolerance_usd: float
    tolerance_share: float
    token_tolerance_share: float


CONFIG = config_for(__name__, ReconcileConfig)

MATCH = "match"
NOT_LANDED = "not in the Admin API yet (it lags up to 24 hours)"
NOT_BILLED = "local only: not billed to this Console org (subscription or another org)"
ADMIN_ONLY = "Admin only: no local record (another machine, a cloud session or an API call outside Claude Code)"
PRICE_GAP = "same tokens, different cost: price table or discount"
TOKEN_GAP = "tokens differ: telemetry missed requests or counts differently"

_EMPTY = "SELECT NULL::DATE AS day, NULL::VARCHAR AS model, NULL::DOUBLE AS cost_usd, NULL::BIGINT AS tokens LIMIT 0"
_OTEL = """
SELECT ts::DATE AS day, model, sum(cost_usd) AS cost_usd,
    sum(coalesce(input_tokens, 0) + coalesce(output_tokens, 0) + coalesce(cache_read_tokens, 0)
        + coalesce(cache_creation_tokens, 0))::BIGINT AS tokens
FROM otel_events WHERE event_name = 'api_request' GROUP BY ALL
"""
_TRANSCRIPTS = """
SELECT ts::DATE AS day, model, sum(cost_usd) AS cost_usd,
    sum(input_tokens + output_tokens + cache_read_tokens + cache_write_5m_tokens + cache_write_1h_tokens)::BIGINT
        AS tokens
FROM transcript_messages GROUP BY ALL
"""
_ADMIN = """
SELECT day, model, sum(cost_usd) AS cost_usd,
    sum(uncached_input_tokens + cache_read_tokens + cache_write_tokens + output_tokens)::BIGINT AS tokens
FROM company_daily WHERE product = 'claude_code' GROUP BY ALL
"""

# Claude Code spend per UTC day and model, from every source, with the gap and its reason. Only
# days inside the Admin load's range are compared, since outside it the Admin side is unknown.
RECONCILIATION_SQL = """
CREATE OR REPLACE TABLE reconciliation AS
WITH otel AS ({otel}), transcripts AS ({transcripts}), admin AS ({admin}),
keys AS (SELECT day, model FROM otel UNION SELECT day, model FROM transcripts UNION SELECT day, model FROM admin),
sides AS (
    SELECT k.day, k.model,
        o.cost_usd AS otel_usd, t.cost_usd AS transcript_usd, a.cost_usd AS admin_usd,
        CASE WHEN o.day IS NOT NULL THEN 'otel' WHEN t.day IS NOT NULL THEN 'transcripts' END AS local_source,
        coalesce(o.cost_usd, t.cost_usd) AS local_usd,
        coalesce(o.tokens, t.tokens) AS local_tokens,
        a.tokens AS admin_tokens
    FROM keys k
    LEFT JOIN otel o USING (day, model)
    LEFT JOIN transcripts t USING (day, model)
    LEFT JOIN admin a USING (day, model)
    CROSS JOIN admin_meta m
    WHERE k.day >= m.since AND k.day < m.until
)
SELECT s.*,
    coalesce(admin_usd, 0) - coalesce(local_usd, 0) AS gap_usd,
    CASE
        WHEN admin_usd IS NULL AND (m.refreshed_at IS NULL OR day >= m.refreshed_at::DATE) THEN $not_landed
        WHEN admin_usd IS NULL THEN $not_billed
        WHEN local_usd IS NULL THEN $admin_only
        WHEN abs(admin_usd - local_usd) <= greatest($tol_usd, $tol_share * greatest(admin_usd, local_usd)) THEN $match
        WHEN abs(admin_tokens - local_tokens) <= $tok_share * greatest(admin_tokens, local_tokens) THEN $price_gap
        ELSE $token_gap
    END AS reason
FROM sides s CROSS JOIN admin_meta m
"""

PRICE_CHECK_SQL = """
CREATE OR REPLACE TABLE admin_price_check AS
SELECT date_trunc('month', day)::DATE AS month, model,
    sum(cost_usd) AS admin_usd, sum(priced_usd) AS priced_usd,
    sum(cost_usd) - sum(priced_usd) AS gap_usd,
    (sum(cost_usd) - sum(priced_usd)) / nullif(sum(priced_usd), 0) AS gap_share,
    CASE
        WHEN sum(priced_usd) IS NULL THEN 'no price in prices.yaml'
        WHEN abs(sum(cost_usd) - sum(priced_usd)) <= greatest($tol_usd, $tol_share * sum(priced_usd)) THEN 'match'
        ELSE 'price table or discount'
    END AS reason
FROM company_daily GROUP BY ALL
"""


@dataclass(frozen=True, slots=True)
class ReasonTotal:
    """How many day and model rows got one reason, and the dollars behind them."""

    reason: str
    rows: int
    local_usd: float
    admin_usd: float


def _tables(con: duckdb.DuckDBPyConnection) -> set[str]:
    return {name for (name,) in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}


def reconcile(con: duckdb.DuckDBPyConnection) -> list[ReasonTotal]:
    """Rebuild `reconciliation` and `admin_price_check`, and total the reconciliation by reason.

    Raises:
        SystemExit: If no Admin data has been loaded yet.
    """
    present = _tables(con)
    if "company_daily" not in present:
        raise SystemExit("No Admin API data in the ledger. Run `ledger load-admin` first.")
    sql = RECONCILIATION_SQL.format(
        otel=_OTEL if "otel_events" in present else _EMPTY,
        transcripts=_TRANSCRIPTS if "transcript_messages" in present else _EMPTY,
        admin=_ADMIN,
    )
    tolerances = {"tol_usd": CONFIG.tolerance_usd, "tol_share": CONFIG.tolerance_share}
    reasons = {
        "not_landed": NOT_LANDED,
        "not_billed": NOT_BILLED,
        "admin_only": ADMIN_ONLY,
        "match": MATCH,
        "price_gap": PRICE_GAP,
        "token_gap": TOKEN_GAP,
    }
    con.execute(sql, tolerances | reasons | {"tok_share": CONFIG.token_tolerance_share})
    con.execute(PRICE_CHECK_SQL, tolerances)
    rows = con.execute(
        """
        SELECT reason, count(*), coalesce(sum(local_usd), 0), coalesce(sum(admin_usd), 0)
        FROM reconciliation GROUP BY reason ORDER BY reason
        """
    ).fetchall()
    return [ReasonTotal(reason, count, local, admin) for reason, count, local, admin in rows]


def format_reconciliation(totals: list[ReasonTotal]) -> str:
    """The totals as a few lines for the terminal."""
    if not totals:
        return "Nothing to reconcile: no Claude Code spend in the Admin range, locally or in the API."
    lines = [
        f"{t.rows:>5} day-model rows  local ${t.local_usd:>10,.2f}  admin ${t.admin_usd:>10,.2f}  {t.reason}"
        for t in totals
    ]
    return "Claude Code spend, local against the Admin API:\n" + "\n".join(lines)
