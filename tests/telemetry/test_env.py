"""Tests for the settings block that turns telemetry on."""

from __future__ import annotations

import json

from app.lib.telemetry.env import CONFIG, cloud_snippet, settings_snippet, telemetry_env


class TestTelemetryEnv:
    def test_traces_only_when_asked(self) -> None:
        assert "OTEL_TRACES_EXPORTER" not in telemetry_env(traces=False)
        assert telemetry_env(traces=True)["CLAUDE_CODE_ENHANCED_TELEMETRY_BETA"] == "1"

    def test_never_sets_a_content_flag(self) -> None:
        assert not set(CONFIG.content_flags) & set(telemetry_env(traces=True))

    def test_snippet_is_pasteable_json(self) -> None:
        block, _, warning = settings_snippet(traces=False).partition("\n\n")
        assert json.loads(block)["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://127.0.0.1:4317"
        assert "OTEL_LOG_USER_PROMPTS" in warning


class TestCloudEnv:
    def test_cloud_sends_json_over_https_and_no_content(self) -> None:
        snippet = cloud_snippet()
        assert "OTEL_EXPORTER_OTLP_PROTOCOL=http/json" in snippet
        assert "OTEL_EXPORTER_OTLP_ENDPOINT=https://" in snippet
        assert not set(CONFIG.content_flags) & set(CONFIG.cloud)

    def test_cloud_rows_are_marked(self) -> None:
        assert CONFIG.cloud["OTEL_RESOURCE_ATTRIBUTES"] == "ledger.source=cloud"
