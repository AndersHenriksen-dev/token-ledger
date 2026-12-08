"""Build the synthetic company: workspaces (one per team), users, API keys, budgets and hourly usage.

Everything comes from one seeded random generator, so the same config gives the same company, ids and token counts
on every run. That keeps tests and dashboards built on the mock stable.
"""

from __future__ import annotations

import random
import string
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from app.lib.shared.settings import Strict, config_for

TOKEN_TYPES = ("uncached_input", "cache_read", "cache_write_5m", "cache_write_1h", "output")
_ID_ALPHABET = string.ascii_letters + string.digits
_ID_LENGTH = 24


class TokenRanges(Strict):
    """Per request token counts by type, each an inclusive [low, high] range."""

    uncached_input: tuple[int, int]
    cache_read: tuple[int, int]
    cache_write_5m: tuple[int, int]
    cache_write_1h: tuple[int, int]
    output: tuple[int, int]


class TeamConfig(Strict):
    """One team: its people, its budget, the models it uses and its production API traffic."""

    name: str
    users: int
    monthly_budget_usd: float
    models: dict[str, int]
    api_requests_per_hour: tuple[int, int]


class SpikeConfig(Strict):
    """A window where one team's requests are multiplied, planted for the company view to find."""

    team: str
    first_day: date
    days: int
    multiplier: float


class CompanyConfig(Strict):
    """The whole synthetic company, as `config/mock_admin/company.yaml` describes it."""

    seed: int
    organization_name: str
    first_day: date
    days: int
    work_start_hour: int
    work_end_hour: int
    active_hours_per_day: tuple[int, int]
    requests_per_active_hour: tuple[int, int]
    tokens_per_request: dict[str, TokenRanges]
    teams: list[TeamConfig]
    spikes: list[SpikeConfig]


@dataclass(frozen=True, slots=True)
class Workspace:
    """A team's workspace, with the monthly budget the company view compares against."""

    id: str
    name: str
    created_at: datetime
    monthly_budget_usd: float


@dataclass(frozen=True, slots=True)
class User:
    """A person in the organization, working in one workspace."""

    id: str
    name: str
    email: str
    workspace_id: str
    added_at: datetime


@dataclass(frozen=True, slots=True)
class ApiKey:
    """A team's production key, which carries its Messages API traffic."""

    id: str
    name: str
    workspace_id: str
    created_at: datetime
    created_by: str


@dataclass(frozen=True, slots=True)
class UsageRecord:
    """One hour of one actor's use of one model through one product. Token counts are totals for the hour."""

    hour: datetime
    workspace_id: str
    api_key_id: str | None
    actor_id: str
    product: str
    model: str
    requests: int
    uncached_input: int
    cache_read: int
    cache_write_5m: int
    cache_write_1h: int
    output: int


@dataclass(frozen=True, slots=True)
class Company:
    """Everything the mock serves."""

    organization_id: str
    name: str
    workspaces: tuple[Workspace, ...]
    users: tuple[User, ...]
    api_keys: tuple[ApiKey, ...]
    records: tuple[UsageRecord, ...]


def _new_id(rng: random.Random, prefix: str) -> str:
    return prefix + "".join(rng.choices(_ID_ALPHABET, k=_ID_LENGTH))


def _org_id(rng: random.Random) -> str:
    """The organization id is a UUID in the real API, so the mock makes one from the same generator."""
    hex_digits = f"{rng.getrandbits(128):032x}"
    return f"{hex_digits[:8]}-{hex_digits[8:12]}-{hex_digits[12:16]}-{hex_digits[16:20]}-{hex_digits[20:]}"


def _tokens(rng: random.Random, ranges: TokenRanges, requests: int) -> dict[str, int]:
    return {kind: requests * rng.randint(*getattr(ranges, kind)) for kind in TOKEN_TYPES}


def _multiplier(day: date, team: str, spikes: list[SpikeConfig]) -> float:
    for spike in spikes:
        if spike.team == team and spike.first_day <= day < spike.first_day + timedelta(days=spike.days):
            return spike.multiplier
    return 1.0


def _record(
    rng: random.Random,
    config: CompanyConfig,
    hour: datetime,
    key: tuple[str, str | None, str, str, str],
    requests: int,
) -> UsageRecord:
    workspace_id, api_key_id, actor_id, product, model = key
    tokens = _tokens(rng, config.tokens_per_request[product], requests)
    return UsageRecord(hour, workspace_id, api_key_id, actor_id, product, model, requests, **tokens)


def _claude_code_day(
    rng: random.Random, config: CompanyConfig, team: TeamConfig, user: User, day: date
) -> list[UsageRecord]:
    hours = rng.sample(range(config.work_start_hour, config.work_end_hour), rng.randint(*config.active_hours_per_day))
    scale = _multiplier(day, team.name, config.spikes)
    records = []
    for hour in sorted(hours):
        start = datetime.combine(day, time(hour), tzinfo=UTC)
        for model in sorted(set(rng.choices(list(team.models), weights=list(team.models.values()), k=2))):
            requests = round(rng.randint(*config.requests_per_active_hour) * scale)
            key = (user.workspace_id, None, user.id, "claude_code", model)
            records.append(_record(rng, config, start, key, requests))
    return records


def _api_day(rng: random.Random, config: CompanyConfig, team: TeamConfig, key: ApiKey, day: date) -> list[UsageRecord]:
    scale = _multiplier(day, team.name, config.spikes)
    records = []
    for hour in range(24):
        requests = round(rng.randint(*team.api_requests_per_hour) * scale)
        if requests == 0:
            continue
        model = rng.choices(list(team.models), weights=list(team.models.values()))[0]
        start = datetime.combine(day, time(hour), tzinfo=UTC)
        records.append(_record(rng, config, start, (key.workspace_id, key.id, key.id, "messages_api", model), requests))
    return records


def _team(
    rng: random.Random, config: CompanyConfig, team: TeamConfig
) -> tuple[Workspace, list[User], ApiKey, list[UsageRecord]]:
    created = datetime.combine(config.first_day - timedelta(days=90), time(9), tzinfo=UTC)
    workspace = Workspace(_new_id(rng, "wrkspc_"), team.name, created, team.monthly_budget_usd)
    slug = team.name.lower().replace(" ", "-")
    users = [
        User(_new_id(rng, "user_"), f"{team.name} User {n}", f"{slug}.user{n}@example.com", workspace.id, created)
        for n in range(1, team.users + 1)
    ]
    key = ApiKey(_new_id(rng, "apikey_"), f"{slug}-prod", workspace.id, created, users[0].id)
    records: list[UsageRecord] = []
    for offset in range(config.days):
        day = config.first_day + timedelta(days=offset)
        if day.weekday() < 5:
            for user in users:
                records += _claude_code_day(rng, config, team, user, day)
        records += _api_day(rng, config, team, key, day)
    return workspace, users, key, records


def build_company(config: CompanyConfig) -> Company:
    """Generate the company the config describes. Pure apart from the seeded generator it owns."""
    rng = random.Random(config.seed)
    organization_id = _org_id(rng)
    workspaces, users, keys, records = [], [], [], []
    for team in config.teams:
        workspace, team_users, key, team_records = _team(rng, config, team)
        workspaces.append(workspace)
        users += team_users
        keys.append(key)
        records += team_records
    return Company(
        organization_id, config.organization_name, tuple(workspaces), tuple(users), tuple(keys), tuple(records)
    )


def load_company() -> Company:
    """The company from the repo's own config."""
    return build_company(config_for(__name__, CompanyConfig))
