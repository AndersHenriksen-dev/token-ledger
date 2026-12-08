"""Answer the Usage and Cost analytics endpoints from the synthetic company, in the real API's shapes.

`GET /v1/organizations/analytics/usage` and `/cost` take the same query: a time range, optional buckets, up to five
group-by dimensions, filters, ordering and a page cursor. This module turns that query into the response body. It is
pure: the server parses the request and writes the bytes.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import AwareDatetime, ValidationError

from app.lib.ledger.prices import PER_MILLION, PRICES, PriceTable, price_key
from app.lib.mock_admin.company import TOKEN_TYPES, Company, UsageRecord
from app.lib.shared.settings import Strict, config_for

# A response body: it leaves the process as JSON, so nothing narrower than Any describes its values.
Body = dict[str, Any]
Endpoint = Literal["usage", "cost"]

DIMENSIONS = (
    "actor",
    "actor_type",
    "agent_id",
    "api_key_id",
    "claude_tag_category",
    "claude_tag_user_id",
    "context_window",
    "deployment_id",
    "environment_id",
    "inference_geo",
    "model",
    "organization_id",
    "product",
    "rbac_group_id",
    "service_tier",
    "session_id",
    "slack_channel_id",
    "speed",
    "user_profile_id",
    "workspace_id",
)
COST_SPLITS = ("cost_type", "token_type")
ORDER_BY: dict[Endpoint, tuple[str, ...]] = {
    "usage": ("total_tokens", "output_tokens", "uncached_input_tokens", "requests", "time"),
    "cost": ("amount", "list_amount", "time"),
}
# The real API's name for each of the company's token types, as the cost endpoint's token_type split shows it.
TOKEN_TYPE_NAMES = {
    "uncached_input": "uncached_input_tokens",
    "cache_read": "cache_read_input_tokens",
    "cache_write_5m": "cache_creation.ephemeral_5m_input_tokens",
    "cache_write_1h": "cache_creation.ephemeral_1h_input_tokens",
    "output": "output_tokens",
}
_RATE_FIELDS = {
    "uncached_input": "input",
    "cache_read": "cache_read",
    "cache_write_5m": "cache_write_5m",
    "cache_write_1h": "cache_write_1h",
    "output": "output",
}
_BUCKETS = {"1m": timedelta(minutes=1), "1h": timedelta(hours=1), "1d": timedelta(days=1)}
_LIST_PARAMS = frozenset({"group_by", "models", "workspace_ids", "api_key_ids", "actor_ids", "actor_types", "products"})
_CENTS_PER_DOLLAR = 100
_PAGE_PREFIX = "page_"


class AnalyticsLimits(Strict):
    """The real API's limits, and the values of dimensions the company does not vary."""

    max_span_days: int
    max_minute_span_hours: int
    max_group_by: int
    default_limit: int
    max_limit: int
    constant_dimensions: dict[str, str]


LIMITS = config_for(__name__, AnalyticsLimits)


class QueryError(ValueError):
    """A request the real API would reject with 400 invalid_request_error."""


class AnalyticsQuery(Strict):
    """The query string, parsed. A parameter the mock does not support fails here, as an unknown key."""

    starting_at: AwareDatetime
    ending_at: AwareDatetime | None = None
    time_bucket_width: Literal["1m", "1h", "1d"] | None = None
    group_by: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    workspace_ids: tuple[str, ...] = ()
    api_key_ids: tuple[str, ...] = ()
    actor_ids: tuple[str, ...] = ()
    actor_types: tuple[Literal["api_actor", "federated_actor", "service_account_actor", "user_actor"], ...] = ()
    products: tuple[str, ...] = ()
    order_by: str | None = None
    order: Literal["asc", "desc"] = "desc"
    limit: int = LIMITS.default_limit
    page: str | None = None


@dataclass(frozen=True, slots=True)
class Window:
    """The checked time range, rounded down to the bucket, and the bucket size (None for one total per group)."""

    start: datetime
    end: datetime
    bucket: timedelta | None


@dataclass(slots=True)
class Totals:
    """What one row adds up: requests, tokens by type, and cost in cents by type."""

    requests: int = 0
    tokens: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TOKEN_TYPES, 0))
    cents: dict[str, float] = field(default_factory=lambda: dict.fromkeys(TOKEN_TYPES, 0.0))


def parse_query(params: dict[str, list[str]]) -> AnalyticsQuery:
    """Read the query string, where list parameters may be written `group_by[]=a&group_by[]=b`."""
    values: dict[str, str | list[str]] = {}
    for raw_name, raw_values in params.items():
        name = raw_name.removesuffix("[]")
        if name in _LIST_PARAMS:
            values[name] = raw_values
        elif len(raw_values) == 1:
            values[name] = raw_values[0]
        else:
            raise QueryError(f"{name}: give one value, not {len(raw_values)}")
    try:
        return AnalyticsQuery.model_validate(values)
    except ValidationError as error:
        raise QueryError("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors())) from error


def _floor(moment: datetime, step: timedelta) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return epoch + (moment.astimezone(UTC) - epoch) // step * step


def check_window(query: AnalyticsQuery, now: datetime) -> Window:
    """Apply the real API's range rules: default end, span limits, and rounding down to the bucket or the hour."""
    if query.time_bucket_width is not None and query.ending_at is None:
        raise QueryError("ending_at is required when time_bucket_width is set")
    end = query.ending_at or min(now, query.starting_at + timedelta(days=LIMITS.max_span_days))
    if end <= query.starting_at:
        raise QueryError("ending_at must be after starting_at")
    max_span, limit_text = timedelta(days=LIMITS.max_span_days), f"{LIMITS.max_span_days} days"
    if query.time_bucket_width == "1m":
        max_span, limit_text = timedelta(hours=LIMITS.max_minute_span_hours), f"{LIMITS.max_minute_span_hours} hours"
    if end - query.starting_at > max_span:
        raise QueryError(f"the range may span at most {limit_text}")
    bucket = _BUCKETS[query.time_bucket_width] if query.time_bucket_width else None
    step = bucket or _BUCKETS["1h"]
    window = Window(_floor(query.starting_at, step), _floor(end, step), bucket)
    if window.end <= window.start:
        raise QueryError(f"the range is empty once rounded down to whole {query.time_bucket_width or '1h'} buckets")
    return window


def check_grouping(query: AnalyticsQuery, endpoint: Endpoint) -> None:
    """Group-by dimensions, cost splits, order_by and limit must be ones the endpoint accepts."""
    allowed = DIMENSIONS + COST_SPLITS if endpoint == "cost" else DIMENSIONS
    unknown = [name for name in query.group_by if name not in allowed]
    if unknown:
        raise QueryError(f"group_by: not a {endpoint} dimension: {', '.join(unknown)}")
    if len([name for name in query.group_by if name not in COST_SPLITS]) > LIMITS.max_group_by:
        raise QueryError(f"group_by: at most {LIMITS.max_group_by} dimensions")
    if query.order_by is not None and query.order_by not in ORDER_BY[endpoint]:
        raise QueryError(f"order_by: one of {', '.join(ORDER_BY[endpoint])}")
    if not 1 <= query.limit <= LIMITS.max_limit:
        raise QueryError(f"limit: between 1 and {LIMITS.max_limit}")


def _actor_type(actor_id: str) -> str:
    return "user_actor" if actor_id.startswith("user_") else "api_actor"


def dimension_value(record: UsageRecord, dimension: str, company: Company) -> str | None:
    """A record's value for one group-by dimension. Dimensions the company does not model are null."""
    match dimension:
        case "actor":
            return record.actor_id
        case "actor_type":
            return _actor_type(record.actor_id)
        case "model" | "workspace_id" | "api_key_id" | "product":
            value: str | None = getattr(record, dimension)
            return value
        case "organization_id":
            return company.organization_id
        case _:
            return LIMITS.constant_dimensions.get(dimension)


def _matches(record: UsageRecord, query: AnalyticsQuery, window: Window) -> bool:
    filters: list[tuple[tuple[str, ...], str | None]] = [
        (query.models, record.model),
        (query.workspace_ids, record.workspace_id),
        (query.api_key_ids, record.api_key_id or ""),
        (query.actor_ids, record.actor_id),
        (query.actor_types, _actor_type(record.actor_id)),
        (query.products, record.product),
    ]
    in_window = window.start <= record.hour < window.end
    return in_window and all(not wanted or value in wanted for wanted, value in filters)


def _cents(record: UsageRecord, table: PriceTable) -> dict[str, float]:
    key = price_key(record.model, table)
    if key is None:
        raise ValueError(f"No price for {record.model}; add it to config/ledger/prices.yaml")
    price = table.models[key]
    return {
        kind: getattr(record, kind) * getattr(price, _RATE_FIELDS[kind]) / PER_MILLION * _CENTS_PER_DOLLAR
        for kind in TOKEN_TYPES
    }


def aggregate(
    company: Company, query: AnalyticsQuery, window: Window, table: PriceTable = PRICES
) -> dict[tuple[datetime, tuple[str | None, ...]], Totals]:
    """Sum the matching records into one Totals per (bucket start, group values)."""
    dimensions = [name for name in query.group_by if name in DIMENSIONS]
    rows: dict[tuple[datetime, tuple[str | None, ...]], Totals] = defaultdict(Totals)
    for record in company.records:
        if not _matches(record, query, window):
            continue
        start = _floor(record.hour, window.bucket) if window.bucket else window.start
        totals = rows[start, tuple(dimension_value(record, name, company) for name in dimensions)]
        totals.requests += record.requests
        for kind, cents in _cents(record, table).items():
            totals.tokens[kind] += getattr(record, kind)
            totals.cents[kind] += cents
    return rows


def _sort_value(totals: Totals, order_by: str) -> float:
    match order_by:
        case "requests":
            return totals.requests
        case "uncached_input_tokens":
            return totals.tokens["uncached_input"]
        case "output_tokens":
            return totals.tokens["output"]
        case "total_tokens":
            return sum(totals.tokens.values())
        case _:
            return sum(totals.cents.values())


def order_rows(
    rows: dict[tuple[datetime, tuple[str | None, ...]], Totals], query: AnalyticsQuery, endpoint: Endpoint
) -> list[tuple[datetime, tuple[str | None, ...], Totals]]:
    """Sort by the requested column, with time and group values breaking ties so pages never shuffle."""
    order_by = query.order_by or ORDER_BY[endpoint][0]
    ordered = sorted(
        ((start, group, totals) for (start, group), totals in rows.items()), key=lambda r: (r[0], str(r[1]))
    )
    if order_by == "time":
        return ordered[::-1] if query.order == "desc" else ordered
    return sorted(ordered, key=lambda row: _sort_value(row[2], order_by), reverse=query.order == "desc")


def _query_hash(query: AnalyticsQuery, endpoint: Endpoint) -> str:
    return hashlib.sha256(f"{endpoint}{query.model_dump_json(exclude={'page'})}".encode()).hexdigest()[:16]


def _encode_page(offset: int, query: AnalyticsQuery, endpoint: Endpoint) -> str:
    raw = json.dumps({"offset": offset, "query": _query_hash(query, endpoint)}).encode()
    return _PAGE_PREFIX + base64.urlsafe_b64encode(raw).decode()


def page_offset(query: AnalyticsQuery, endpoint: Endpoint) -> int:
    """Where the page starts. A cursor only works with the same parameters it was issued for."""
    if query.page is None:
        return 0
    try:
        cursor = json.loads(base64.urlsafe_b64decode(query.page.removeprefix(_PAGE_PREFIX)))
        offset, issued_for = int(cursor["offset"]), cursor["query"]
    except (binascii.Error, ValueError, KeyError, TypeError) as error:
        raise QueryError("page: not a cursor this endpoint issued") from error
    if issued_for != _query_hash(query, endpoint) or offset < 0:
        raise QueryError("page: the other parameters must stay as they were when the cursor was issued")
    return offset


def _actor(actor_id: str, company: Company) -> Body:
    user = next((user for user in company.users if user.id == actor_id), None)
    if user is not None:
        return {
            "type": "user_actor",
            "user_id": user.id,
            "name": user.name,
            "email_address": user.email,
            "deleted": False,
        }
    key = next(key for key in company.api_keys if key.id == actor_id)
    return {"type": "api_actor", "api_key_id": key.id, "name": key.name}


def _group(query: AnalyticsQuery, values: tuple[str | None, ...], company: Company, endpoint: Endpoint) -> Body:
    group: Body = dict.fromkeys(DIMENSIONS)
    if endpoint == "cost":
        group |= dict.fromkeys(COST_SPLITS)
    grouped = dict(zip([name for name in query.group_by if name in DIMENSIONS], values, strict=True))
    group |= grouped
    actor_id = grouped.get("actor")
    if actor_id is not None:
        group["actor"] = _actor(actor_id, company)
    return group


def _usage(totals: Totals) -> Body:
    tokens = totals.tokens
    return {
        "uncached_input_tokens": tokens["uncached_input"],
        "cache_creation": {
            "ephemeral_1h_input_tokens": tokens["cache_write_1h"],
            "ephemeral_5m_input_tokens": tokens["cache_write_5m"],
        },
        "cache_read_input_tokens": tokens["cache_read"],
        "output_tokens": tokens["output"],
        "total_tokens": sum(tokens.values()),
        "server_tool_use": {"web_search_requests": 0},
        "requests": totals.requests,
    }


def _cost(cents: float, requests: int | None) -> Body:
    """Amounts are decimal strings in cents with six places. No discounts here, so amount equals list_amount."""
    amount = f"{cents:.6f}"
    return {"currency": "USD", "amount": amount, "list_amount": amount, "requests": requests}


def _cost_rows(base: Body, query: AnalyticsQuery, totals: Totals) -> list[Body]:
    """One row per group, or one per cost type or token type when the query splits by them.

    The real API's `limit` counts groups and not these split rows, so a page can hold up to five times `limit` rows.
    """
    if "token_type" in query.group_by:
        return [
            base
            | {"group": base["group"] | {"cost_type": "tokens", "token_type": TOKEN_TYPE_NAMES[kind]}}
            | {"cost": _cost(totals.cents[kind], None)}
            for kind in TOKEN_TYPES
        ]
    if "cost_type" in query.group_by:
        return [
            base
            | {"group": base["group"] | {"cost_type": "tokens"}}
            | {"cost": _cost(sum(totals.cents.values()), None)}
        ]
    return [base | {"cost": _cost(sum(totals.cents.values()), totals.requests)}]


def _data_refreshed_at(company: Company) -> str | None:
    """The mock's data is complete up to the end of its last hour of usage."""
    if not company.records:
        return None
    return timestamp(max(record.hour for record in company.records) + timedelta(hours=1))


def timestamp(moment: datetime) -> str:
    """A UTC time as the API writes it: `2026-09-01T00:00:00Z`."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def report(company: Company, params: dict[str, list[str]], endpoint: Endpoint, now: datetime) -> Body:
    """The full response body for one request to the usage or cost endpoint.

    Raises:
        QueryError: For anything the real API would answer with 400.
    """
    query = parse_query(params)
    window = check_window(query, now)
    check_grouping(query, endpoint)
    offset = page_offset(query, endpoint)
    ordered = order_rows(aggregate(company, query, window), query, endpoint)
    page = ordered[offset : offset + query.limit]
    data: list[Body] = []
    for start, values, totals in page:
        end = start + window.bucket if window.bucket else window.end
        base: Body = {
            "starting_at": timestamp(start),
            "ending_at": timestamp(end),
            "group": _group(query, values, company, endpoint),
        }
        data += [base | {"usage": _usage(totals)}] if endpoint == "usage" else _cost_rows(base, query, totals)
    has_more = offset + query.limit < len(ordered)
    return {
        "data": data,
        "has_more": has_more,
        "next_page": _encode_page(offset + query.limit, query, endpoint) if has_more else None,
        "data_refreshed_at": _data_refreshed_at(company) if data else None,
    }
