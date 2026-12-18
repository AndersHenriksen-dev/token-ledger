"""Pull the telemetry that cloud sessions sent to the Cloudflare receiver into the raw otel folder.

Cloud sessions run on claude.ai and leave no transcripts on this PC, so this is the only record of them. The files are
written in the Collector's JSON-lines shape, which lets `load-otel` read cloud and local telemetry the same way.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.lib.shared.settings import REPO_ROOT, Strict, config_for
from app.lib.telemetry.otlp import Signal


class CloudConfig(Strict):
    """Where the receiver is and how pulled files are named."""

    base_url: str
    timeout_seconds: float
    user_agent: str
    file_pattern: str


CONFIG = config_for(__name__, CloudConfig)


class CloudSecrets(BaseSettings):
    """The pull token, from the environment or the git-ignored `.env`. Never printed or stored."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    cloud_otel_pull_token: SecretStr | None = None


class Batch(BaseModel):
    """One export as the receiver stored it: the OTLP JSON body on one line."""

    model_config = ConfigDict(extra="ignore")

    id: int
    signal: Signal
    body: str


class Page(BaseModel):
    """One answer from `/pull`. An empty list means everything has been read."""

    model_config = ConfigDict(extra="ignore")

    batches: list[Batch]


@dataclass(frozen=True, slots=True)
class Pulled:
    """What one pull wrote."""

    batches: int
    files: list[Path]


_LAST_ID = re.compile(r"-cloud-\d+-(\d+)\.jsonl$")


def last_pulled(folder: Path) -> int:
    """The highest batch id already on disk, so a pull never fetches a batch twice."""
    ids = [int(match.group(1)) for path in folder.glob("*-cloud-*.jsonl") if (match := _LAST_ID.search(path.name))]
    return max(ids, default=0)


def write_batches(folder: Path, batches: list[Batch]) -> list[Path]:
    """Write one file per signal for a page of batches, one OTLP body per line, as the Collector does."""
    by_signal: dict[Signal, list[Batch]] = defaultdict(list)
    for batch in batches:
        by_signal[batch.signal].append(batch)
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for signal, group in sorted(by_signal.items()):
        path = folder / CONFIG.file_pattern.format(signal=signal, first=group[0].id, last=group[-1].id)
        path.write_text("".join(batch.body + "\n" for batch in group), encoding="utf-8")
        paths.append(path)
    return paths


def fetch_page(token: SecretStr, after: int) -> Page:
    """Read the next batches after `after` from the receiver."""
    url = f"{CONFIG.base_url}/pull?{urlencode({'after': after})}"
    # Cloudflare refuses urllib's default user agent with a 403, so the request names itself.
    headers = {"Authorization": f"Bearer {token.get_secret_value()}", "User-Agent": CONFIG.user_agent}
    request = Request(url, headers=headers)
    with urlopen(request, timeout=CONFIG.timeout_seconds) as response:
        return Page.model_validate(json.load(response))


def pull_cloud(folder: Path, secrets: CloudSecrets | None = None) -> Pulled:
    """Fetch every batch newer than what is on disk and write it under `folder`.

    Raises:
        SystemExit: If no pull token is set.
    """
    token = (secrets or CloudSecrets()).cloud_otel_pull_token
    if token is None:
        raise SystemExit("Set CLOUD_OTEL_PULL_TOKEN in .env to pull cloud session telemetry.")
    after, count, files = last_pulled(folder), 0, []
    while batches := fetch_page(token, after).batches:
        files += write_batches(folder, batches)
        count += len(batches)
        after = batches[-1].id
    return Pulled(count, files)
