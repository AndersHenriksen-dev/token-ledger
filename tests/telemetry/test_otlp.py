"""Tests for reading the Collector's OTLP JSON lines, and for what never gets read."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

import yaml

from app.lib.shared.settings import REPO_ROOT
from app.lib.telemetry.otlp import CONFIG, Telemetry, read_lines, read_telemetry

# Written by the real Collector (otelcol-contrib 0.166.0, collector/otel-collector.yaml) from
# synthetic Claude Code exports that carried a fake prompt, command, e-mail and tool output.
FIXTURE = Path(__file__).parents[1] / "fixtures" / "otel"


def _kv(key: str, value: str) -> dict[str, object]:
    return {"key": key, "value": {"stringValue": value}}


# What a log export would hold if it reached the loader without passing the Collector.
UNREDACTED_LOGS = json.dumps(
    {
        "resourceLogs": [
            {
                "resource": {"attributes": [_kv("user.email", "someone@example.com")]},
                "scopeLogs": [
                    {
                        "logRecords": [
                            {
                                "timeUnixNano": "1796590810000000000",
                                "attributes": [
                                    _kv("event.name", "user_prompt"),
                                    _kv("session.id", "s1"),
                                    _kv("prompt", "SECRET_PROMPT"),
                                    _kv("prompt_text", "SECRET_PROMPT"),
                                ],
                            },
                            {
                                "timeUnixNano": "1796590811000000000",
                                "attributes": [_kv("event.name", "api_request_body"), _kv("body", "SECRET_PROMPT")],
                            },
                        ]
                    }
                ],
            }
        ]
    }
)
UNREDACTED_SPANS = json.dumps(
    {
        "resourceSpans": [
            {
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "t1",
                                "spanId": "s1",
                                "name": "claude_code.tool",
                                "startTimeUnixNano": "1796590810000000000",
                                "endTimeUnixNano": "1796590812500000000",
                                "status": {"code": 2},
                                "attributes": [_kv("tool_name", "Bash"), _kv("full_command", "export K=SECRET")],
                                "events": [{"name": "tool.output", "attributes": [_kv("output", "SECRET")]}],
                            }
                        ]
                    }
                ]
            }
        ]
    }
)


class TestFixture:
    def test_reads_every_signal(self) -> None:
        telemetry = read_telemetry(FIXTURE)
        assert (telemetry.files, telemetry.lines, telemetry.bad_lines) == (3, 3, 0)
        assert (len(telemetry.metric_points), len(telemetry.events), len(telemetry.spans)) == (10, 7, 4)

    def test_collector_already_redacted_everything(self) -> None:
        telemetry = read_telemetry(FIXTURE)
        assert (telemetry.redacted_attributes, telemetry.dropped_events) == (0, 0)
        text = "".join(path.read_text(encoding="utf-8") for path in FIXTURE.glob("*.jsonl"))
        for secret in ("SECRET", "FAKE_VALUE", "PRIVATE", "someone@", "api_request_body", "tool.output"):
            assert secret not in text

    def test_metric_values_and_kinds(self) -> None:
        points = read_telemetry(FIXTURE).metric_points
        cost = [p for p in points if p.metric == "claude_code.cost.usage"]
        assert sum(p.value for p in cost) == 0.4
        assert {p.temporality for p in cost} == {"delta"}
        assert {p.temporality for p in points if p.metric == "claude_code.active_time.total"} == {"gauge"}
        tokens = [p for p in points if p.metric == "claude_code.token.usage"]
        assert {p.attributes["type"] for p in tokens} == {"input", "output", "cacheRead", "cacheCreation"}

    def test_event_names_and_timestamps(self) -> None:
        events = read_telemetry(FIXTURE).events
        assert [e.name for e in events].count("api_request") == 3
        assert events[0].ts == datetime(2026, 12, 6, 21, 0, 10)
        assert "event.name" not in events[0].attributes


class TestRedaction:
    def test_loader_drops_content_the_collector_missed(self) -> None:
        telemetry = Telemetry()
        read_lines("logs", [UNREDACTED_LOGS], telemetry)
        read_lines("traces", [UNREDACTED_SPANS], telemetry)
        assert "SECRET" not in repr(telemetry) and "someone@" not in repr(telemetry)
        assert [e.name for e in telemetry.events] == ["user_prompt"]
        assert (telemetry.redacted_attributes, telemetry.dropped_events) == (4, 1)
        assert telemetry.spans[0].status == "error"

    def test_collector_appends_so_a_restart_keeps_old_exports(self) -> None:
        collector = yaml.safe_load((REPO_ROOT / "collector" / "otel-collector.yaml").read_text(encoding="utf-8"))
        files = {name: cfg for name, cfg in collector["exporters"].items() if name.startswith("file/")}
        assert len(files) == 3 and all(cfg.get("append") is True for cfg in files.values())

    def test_collector_deletes_every_key_the_loader_drops(self) -> None:
        collector = yaml.safe_load((REPO_ROOT / "collector" / "otel-collector.yaml").read_text(encoding="utf-8"))
        deleted = {action["key"] for action in collector["processors"]["attributes/redact"]["actions"]}
        assert deleted == set(CONFIG.redacted_keys)
        resource = {action["key"] for action in collector["processors"]["resource/redact"]["attributes"]}
        assert resource <= set(CONFIG.redacted_keys)
        dropped = " ".join(collector["processors"]["filter/content"]["logs"]["log_record"])
        assert all(f'"{name}"' in dropped for name in CONFIG.dropped_events)


class TestFiles:
    def test_bad_and_blank_lines_are_counted_not_fatal(self) -> None:
        telemetry = Telemetry()
        read_lines("metrics", ['{"resourceMetrics": [{"scopeMetrics": [', "", "not json"], telemetry)
        assert (telemetry.lines, telemetry.bad_lines) == (2, 2)

    def test_rotated_files_are_read(self, tmp_path: Path) -> None:
        shutil.copy(FIXTURE / "logs.jsonl", tmp_path / "logs.jsonl")
        shutil.copy(FIXTURE / "logs.jsonl", tmp_path / "logs-2026-12-01T00-00-00.000.jsonl")
        assert len(read_telemetry(tmp_path).events) == 14

    def test_empty_folder_reads_nothing(self, tmp_path: Path) -> None:
        assert read_telemetry(tmp_path).files == 0


class TestEdgeCases:
    def test_redacts_inside_nested_values(self) -> None:
        nested = {"kvlistValue": {"values": [_kv("prompt", "SECRET"), _kv("ok", "kept")]}}
        line = UNREDACTED_LOGS.replace(
            '{"key": "session.id"', '{"key": "extra", "value": ' + json.dumps(nested) + '}, {"key": "session.id"', 1
        )
        telemetry = Telemetry()
        read_lines("logs", [line], telemetry)
        assert "SECRET" not in repr(telemetry) and "kept" in repr(telemetry)

    def test_timestamp_out_of_range_is_a_bad_line(self) -> None:
        telemetry = Telemetry()
        read_lines("logs", [UNREDACTED_LOGS.replace("1796590810000000000", "1" + "0" * 21)], telemetry)
        assert telemetry.bad_lines == 1
