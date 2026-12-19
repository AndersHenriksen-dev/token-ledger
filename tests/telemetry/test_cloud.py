"""Tests for pulling cloud session telemetry from the receiver."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import SecretStr

from app.lib.telemetry import cloud
from app.lib.telemetry.cloud import (
    Batch,
    CloudSecrets,
    Page,
    SessionsPage,
    last_pulled,
    pull_cloud,
    write_batches,
)
from app.lib.telemetry.otlp import read_telemetry

FIXTURES = Path(__file__).parents[1] / "fixtures" / "otel"


def _body(signal: str) -> str:
    return (FIXTURES / f"{signal}.jsonl").read_text(encoding="utf-8").splitlines()[0]


def _secrets() -> CloudSecrets:
    return CloudSecrets(cloud_otel_pull_token=SecretStr("test-token"))


class TestFiles:
    def test_cursor_is_the_highest_last_id_on_disk(self, tmp_path: Path) -> None:
        (tmp_path / "metrics-cloud-000000001-000000007.jsonl").touch()
        (tmp_path / "logs-cloud-000000008-000000012.jsonl").touch()
        (tmp_path / "metrics.jsonl").touch()
        assert last_pulled(tmp_path) == 12

    def test_empty_folder_starts_at_zero(self, tmp_path: Path) -> None:
        assert last_pulled(tmp_path / "missing") == 0

    def test_written_files_load_like_collector_output(self, tmp_path: Path) -> None:
        batches = [Batch(id=3, signal="metrics", body=_body("metrics")), Batch(id=4, signal="logs", body=_body("logs"))]
        paths = write_batches(tmp_path, batches)
        assert sorted(p.name for p in paths) == [
            "logs-cloud-000000004-000000004.jsonl",
            "metrics-cloud-000000003-000000003.jsonl",
        ]
        telemetry = read_telemetry(tmp_path)
        assert telemetry.files == 2
        assert telemetry.bad_lines == 0
        assert telemetry.metric_points
        assert telemetry.events


class TestPull:
    def test_pulls_every_page_after_the_cursor(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        (tmp_path / "metrics-cloud-000000001-000000002.jsonl").touch()
        pages = {
            2: Page(batches=[Batch(id=3, signal="metrics", body=_body("metrics"))]),
            3: Page(batches=[Batch(id=4, signal="logs", body=_body("logs"))]),
            4: Page(batches=[]),
        }
        asked: list[int] = []

        def fake_fetch(token: SecretStr, after: int) -> Page:
            asked.append(after)
            return pages[after]

        monkeypatch.setattr(cloud, "fetch_page", fake_fetch)
        monkeypatch.setattr(cloud, "fetch_sessions", lambda token: SessionsPage(records=['{"id": "s1"}']))
        pulled = pull_cloud(tmp_path, tmp_path / "cloud", date(2026, 12, 19), _secrets())
        assert asked == [2, 3, 4]
        assert pulled.batches == 2
        assert last_pulled(tmp_path) == 4
        assert pulled.sessions == 1
        written = tmp_path / "cloud" / "sessions-receiver-2026-12-19.jsonl"
        assert written.read_text(encoding="utf-8") == '{"id": "s1"}\n'

    def test_no_session_records_writes_no_file(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(cloud, "fetch_page", lambda token, after: Page(batches=[]))
        monkeypatch.setattr(cloud, "fetch_sessions", lambda token: SessionsPage(records=[]))
        pulled = pull_cloud(tmp_path, tmp_path / "cloud", date(2026, 12, 19), _secrets())
        assert (pulled.batches, pulled.sessions, pulled.files) == (0, 0, [])

    def test_refuses_without_a_token(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit, match="CLOUD_OTEL_PULL_TOKEN"):
            pull_cloud(tmp_path, tmp_path / "cloud", date(2026, 12, 19), CloudSecrets(cloud_otel_pull_token=None))

    def test_stops_when_the_receiver_repeats_a_batch(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        (tmp_path / "metrics-cloud-000000001-000000005.jsonl").touch()
        stale = Page(batches=[Batch(id=5, signal="metrics", body=_body("metrics"))])
        monkeypatch.setattr(cloud, "fetch_page", lambda token, after: stale)
        with pytest.raises(SystemExit, match="again"):
            pull_cloud(tmp_path, tmp_path / "cloud", date(2026, 12, 19), _secrets())
