"""Read workspaces, usage and cost from the Admin API, the mock or the real Console organization.

The client only reads. It pages through every list and analytics answer, splits long ranges into the 31-day chunks
the API allows, and parses each answer into typed rows at this edge, so nothing behind it handles raw JSON.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from http import HTTPStatus
from typing import Literal
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pydantic import AwareDatetime, BaseModel, ConfigDict, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.lib.mock_admin.server import CONFIG as MOCK
from app.lib.shared.settings import REPO_ROOT, Strict, config_for

Source = Literal["mock", "real"]
_MAX_WAIT_SECONDS = 300.0
_MAX_PAGES = 10_000
_RETRY_STATUSES = frozenset({HTTPStatus.TOO_MANY_REQUESTS, 500, 502, 503, 504, 529})


class ClientConfig(Strict):
    """Where each source lives, the headers it needs, and how a range is grouped, chunked and paged."""

    base_urls: dict[Source, str]
    anthropic_version: str
    beta: str
    group_by: list[str]
    bucket: Literal["1h", "1d"]
    chunk_days: int
    page_limit: int
    default_days: int
    timeout_seconds: float
    max_retries: int
    backoff_seconds: float


CONFIG = config_for(__name__, ClientConfig)


class AdminSecrets(BaseSettings):
    """The real Admin key, from the environment or the git-ignored `.env`. Never logged, never stored."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    anthropic_admin_key: SecretStr | None = None


class Lenient(BaseModel):
    """An API answer: unknown fields are ignored, because the real API may add fields the mock does not know.

    Config files use `Strict` to catch typos; here a new field from Anthropic must not break the load.
    """

    model_config = ConfigDict(extra="ignore")


class Actor(Lenient):
    """Who made the requests: a user (Console or Claude Code login) or an API key."""

    type: str
    user_id: str | None = None
    api_key_id: str | None = None
    name: str | None = None

    @property
    def id(self) -> str | None:
        """The user id or the API key id, whichever this actor has."""
        return self.user_id or self.api_key_id


class Group(Lenient):
    """The group-by values of one row. A dimension the query did not group by is null."""

    workspace_id: str | None = None
    actor: Actor | None = None
    model: str | None = None
    product: str | None = None
    speed: str | None = None


class CacheCreation(Lenient):
    """Cache write tokens, split by the cache's time to live."""

    ephemeral_5m_input_tokens: int = 0
    ephemeral_1h_input_tokens: int = 0


class Usage(Lenient):
    """Token counts and requests for one row."""

    uncached_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation: CacheCreation = CacheCreation()
    output_tokens: int = 0
    requests: int | None = None


class Cost(Lenient):
    """Cost as the API writes it: a decimal string in US cents."""

    currency: str
    amount: str
    list_amount: str | None = None


class UsageRow(Lenient):
    """One bucket of usage for one group."""

    starting_at: AwareDatetime
    group: Group
    usage: Usage


class CostRow(Lenient):
    """One bucket of cost for one group."""

    starting_at: AwareDatetime
    group: Group
    cost: Cost


class UsagePage(Lenient):
    """One page of the usage endpoint."""

    data: list[UsageRow]
    has_more: bool
    next_page: str | None = None
    data_refreshed_at: AwareDatetime | None = None


class CostPage(Lenient):
    """One page of the cost endpoint."""

    data: list[CostRow]
    has_more: bool
    next_page: str | None = None
    data_refreshed_at: AwareDatetime | None = None


class Workspace(Lenient):
    """A workspace; in the company view, a team."""

    id: str
    name: str


class WorkspacePage(Lenient):
    """One page of the workspace list."""

    data: list[Workspace]
    has_more: bool
    last_id: str | None = None


class Organization(Lenient):
    """The organization the key belongs to."""

    id: str
    name: str


class Budget(Lenient):
    """A team's monthly budget, from the mock's `/mock/budgets`. The real API has no budgets."""

    workspace_id: str
    monthly_budget_usd: float


class BudgetList(Lenient):
    """The mock's budget list."""

    data: list[Budget]


class AdminApiError(RuntimeError):
    """The API answered with an error, or with a body this client cannot read."""


class _NoRedirects(HTTPRedirectHandler):
    """Refuse every redirect: urllib would resend the x-api-key header to wherever it points."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        """Return no new request, so the 3xx surfaces as an HTTPError."""
        return None


_OPENER = build_opener(_NoRedirects)


@dataclass(frozen=True, slots=True)
class Connection:
    """Where to send requests and the key to send. Built once per load."""

    source: Source
    base_url: str
    key: SecretStr


@dataclass(frozen=True, slots=True)
class CompanyData:
    """Everything one load read from the API."""

    source: Source
    organization: Organization
    workspaces: list[Workspace]
    budgets: dict[str, float]
    usage: list[UsageRow]
    cost: list[CostRow]
    refreshed_at: datetime | None
    since: date
    until: date


def connect(source: Source, secrets: AdminSecrets | None = None) -> Connection:
    """A connection to the mock (with its placeholder key) or the real API (with the key from `.env`).

    Raises:
        SystemExit: If the real API is asked for and no key is set.
    """
    if source == "mock":
        return Connection(source, CONFIG.base_urls["mock"], SecretStr(MOCK.api_key))
    key = (secrets or AdminSecrets()).anthropic_admin_key
    if key is None:
        raise SystemExit("Set ANTHROPIC_ADMIN_KEY in .env (an Admin key, sk-ant-admin...) to read the real API.")
    return Connection(source, CONFIG.base_urls["real"], key)


def _error_message(error: HTTPError) -> str:
    try:
        body = json.load(error)
        return f"{error.code} {body['error']['type']}: {body['error']['message']}"
    except (ValueError, KeyError, TypeError):
        return f"{error.code} {error.reason}"


def _wait_seconds(error: HTTPError, attempt: int) -> float:
    backoff = CONFIG.backoff_seconds * 2.0**attempt
    retry_after: str | None = error.headers.get("retry-after") if error.headers else None
    try:
        wait = float(retry_after) if retry_after else backoff
    except ValueError:
        return backoff
    return wait if 0 <= wait <= _MAX_WAIT_SECONDS else backoff


def get_json(conn: Connection, path: str, params: list[tuple[str, str]]) -> bytes:
    """GET one path and return the body, retrying rate limits and server errors.

    Raises:
        AdminApiError: For any other error answer, or when the retries run out.
    """
    url = f"{conn.base_url}{path}?{urlencode(params)}" if params else f"{conn.base_url}{path}"
    headers = {
        "x-api-key": conn.key.get_secret_value(),
        "anthropic-version": CONFIG.anthropic_version,
        "anthropic-beta": CONFIG.beta,
    }
    for attempt in range(CONFIG.max_retries + 1):
        try:
            with _OPENER.open(Request(url, headers=headers), timeout=CONFIG.timeout_seconds) as response:
                body: bytes = response.read()
                return body
        except HTTPError as error:
            if error.code not in _RETRY_STATUSES or attempt == CONFIG.max_retries:
                raise AdminApiError(f"GET {path}: {_error_message(error)}") from error
            time.sleep(_wait_seconds(error, attempt))
    raise AssertionError("unreachable: the loop returns or raises")


def _parse[T: BaseModel](shape: type[T], body: bytes, path: str) -> T:
    try:
        return shape.model_validate_json(body)
    except ValidationError as error:
        # Only where and what: the input itself could hold personal data such as an email address.
        first = error.errors(include_input=False, include_url=False)[0]
        raise AdminApiError(
            f"GET {path}: unexpected answer: {error.error_count()} problems, first at {first['loc']}: {first['type']}"
        ) from error


def workspaces(conn: Connection) -> list[Workspace]:
    """Every workspace, paged with `after_id`."""
    path, found, after = "/v1/organizations/workspaces", [], None
    for _ in range(_MAX_PAGES):
        params = [("limit", str(CONFIG.page_limit))] + ([("after_id", after)] if after else [])
        page = _parse(WorkspacePage, get_json(conn, path, params), path)
        found += page.data
        if not page.has_more or page.last_id is None or page.last_id == after:
            return found
        after = page.last_id
    raise AdminApiError(f"GET {path}: more than {_MAX_PAGES} pages")


def budgets(conn: Connection) -> dict[str, float]:
    """Monthly budget in USD per workspace id. Only the mock has them; the real API has no budget endpoint."""
    if conn.source != "mock":
        return {}
    page = _parse(BudgetList, get_json(conn, "/mock/budgets", []), "/mock/budgets")
    return {budget.workspace_id: budget.monthly_budget_usd for budget in page.data}


def chunks(since: date, until: date) -> Iterator[tuple[datetime, datetime]]:
    """Split [since, until) into UTC ranges of at most `chunk_days`."""
    start = datetime.combine(since, day_time(), tzinfo=UTC)
    end = datetime.combine(until, day_time(), tzinfo=UTC)
    while start < end:
        stop = min(start + timedelta(days=CONFIG.chunk_days), end)
        yield start, stop
        start = stop


def _analytics_params(start: datetime, end: datetime, page: str | None) -> list[tuple[str, str]]:
    params = [
        ("starting_at", start.strftime("%Y-%m-%dT%H:%M:%SZ")),
        ("ending_at", end.strftime("%Y-%m-%dT%H:%M:%SZ")),
        ("time_bucket_width", CONFIG.bucket),
        ("limit", str(CONFIG.page_limit)),
    ]
    params += [("group_by[]", name) for name in CONFIG.group_by]
    return params + ([("page", page)] if page else [])


def analytics[P: (UsagePage, CostPage)](
    conn: Connection, endpoint: Literal["usage", "cost"], shape: type[P], since: date, until: date
) -> list[P]:
    """Every page of one analytics endpoint over [since, until), chunk by chunk."""
    path = f"/v1/organizations/analytics/{endpoint}"
    pages: list[P] = []
    for start, end in chunks(since, until):
        cursor = None
        for _ in range(_MAX_PAGES):
            page = _parse(shape, get_json(conn, path, _analytics_params(start, end, cursor)), path)
            pages.append(page)
            if not page.has_more or page.next_page is None or page.next_page == cursor:
                break
            cursor = page.next_page
        else:
            raise AdminApiError(f"GET {path}: more than {_MAX_PAGES} pages")
    return pages


def _latest(stamps: list[datetime | None]) -> datetime | None:
    present = [stamp for stamp in stamps if stamp is not None]
    return max(present, default=None)


def read_company(conn: Connection, since: date, until: date) -> CompanyData:
    """Read the organization, its workspaces, budgets, usage and cost over [since, until)."""
    org = _parse(Organization, get_json(conn, "/v1/organizations/me", []), "/v1/organizations/me")
    usage_pages = analytics(conn, "usage", UsagePage, since, until)
    cost_pages = analytics(conn, "cost", CostPage, since, until)
    return CompanyData(
        source=conn.source,
        organization=org,
        workspaces=workspaces(conn),
        budgets=budgets(conn),
        usage=[row for page in usage_pages for row in page.data],
        cost=[row for page in cost_pages for row in page.data],
        refreshed_at=_latest([page.data_refreshed_at for page in usage_pages + cost_pages]),
        since=since,
        until=until,
    )
