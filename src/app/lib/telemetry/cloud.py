"""Pull the telemetry that cloud sessions sent to the Cloudflare receiver into the raw otel folder.

Cloud sessions run on claude.ai and leave no transcripts on this PC, so this is the only record of them. The files are
written in the Collector's JSON-lines shape, which lets `load-otel` read cloud and local telemetry the same way.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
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


class SessionsPage(BaseModel):
    """The answer from `/sessions`: every collected cloud session record, each a JSON line as stored."""

    model_config = ConfigDict(extra="ignore")

    records: list[str]


class Page(BaseModel):
    """One answer from `/pull`. An empty list means everything has been read."""

    model_config = ConfigDict(extra="ignore")

    batches: list[Batch]


@dataclass(frozen=True, slots=True)
class Pulled:
    """What one pull wrote."""

    batches: int
    files: list[Path]
    sessions: int


# The name carries the first and last batch id, and the highest last id is where the next pull starts, so the cursor is
# rebuilt from data/raw/ alone. Fixed in code rather than config: renaming would reset the cursor and duplicate rows.
_FILE_NAME = "{signal}-cloud-{first:09d}-{last:09d}.jsonl"
_LAST_ID = re.compile(r"-cloud-\d{9}-(\d{9})\.jsonl$")


def last_pulled(folder: Path) -> int:
    """The highest batch id already on disk, so a pull never fetches a batch twice."""
    ids = [int(match.group(1)) for path in folder.glob("*-cloud-*.jsonl") if (match := _LAST_ID.search(path.name))]
    return max(ids, default=0)


def write_batches(folder: Path, batches: list[Batch]) -> list[Path]:
    """Write one file per signal for a page of batches, one OTLP body per line, as the Collector does.

    Every file is written under a temporary name first and renamed only when all of them are complete, so a crash
    never leaves a file whose last id moves the cursor past a batch that was not written.
    """
    by_signal: dict[Signal, list[Batch]] = defaultdict(list)
    for batch in batches:
        by_signal[batch.signal].append(batch)
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for signal, group in sorted(by_signal.items()):
        path = folder / _FILE_NAME.format(signal=signal, first=group[0].id, last=group[-1].id)
        temporary = path.with_suffix(".tmp")
        temporary.write_text("".join(batch.body + "\n" for batch in group), encoding="utf-8")
        written.append((temporary, path))
    for temporary, path in written:
        temporary.replace(path)
    return [path for _, path in written]


def _get(token: SecretStr, path: str) -> object:
    # Cloudflare refuses urllib's default user agent with a 403, so the request names itself.
    headers = {"Authorization": f"Bearer {token.get_secret_value()}", "User-Agent": CONFIG.user_agent}
    with urlopen(Request(f"{CONFIG.base_url}{path}", headers=headers), timeout=CONFIG.timeout_seconds) as response:
        return json.load(response)


def fetch_page(token: SecretStr, after: int) -> Page:
    """Read the next batches after `after` from the receiver."""
    return Page.model_validate(_get(token, f"/pull?{urlencode({'after': after})}"))


def fetch_sessions(token: SecretStr) -> SessionsPage:
    """Read every cloud session record the collector stored."""
    return SessionsPage.model_validate(_get(token, "/sessions"))


def write_sessions(folder: Path, records: list[str], today: date) -> Path | None:
    """Write the records as one dated file for `load-cloud`. A later file wins per session, so older ones can stay."""
    if not records:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"sessions-receiver-{today:%Y-%m-%d}.jsonl"
    temporary = path.with_suffix(".tmp")
    temporary.write_text("".join(record + "\n" for record in records), encoding="utf-8")
    temporary.replace(path)
    return path


def pull_cloud(folder: Path, sessions_folder: Path, today: date, secrets: CloudSecrets | None = None) -> Pulled:
    """Fetch every batch newer than what is on disk into `folder`, and the cloud session records into `sessions_folder`.

    Raises:
        SystemExit: If no pull token is set, or the receiver does not move past `after`.
    """
    token = (secrets or CloudSecrets()).cloud_otel_pull_token
    if token is None:
        raise SystemExit("Set CLOUD_OTEL_PULL_TOKEN in .env to pull cloud session telemetry.")
    after, count, files = last_pulled(folder), 0, []
    while batches := fetch_page(token, after).batches:
        if batches[0].id <= after:
            raise SystemExit(f"The receiver sent batch {batches[0].id} again after {after}; stopping.")
        files += write_batches(folder, batches)
        count += len(batches)
        after = batches[-1].id
    records = fetch_sessions(token).records
    written = write_sessions(sessions_folder, records, today)
    return Pulled(count, files + ([written] if written else []), len(records))
