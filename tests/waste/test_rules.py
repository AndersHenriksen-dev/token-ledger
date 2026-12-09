"""Tests for the waste rules: each rule fires on a planted case, with the cost worked out by hand."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import duckdb
import pytest

from app.lib.ledger.store import write_ledger
from app.lib.transcripts.parse import ApiCall, Session, ToolCall, Transcripts
from app.lib.waste.rules import CONFIG, WasteHit, find_waste, write_waste

START = datetime(2026, 12, 1, 9, 0)
MAIN = "s-main"
AGENT = "s-agent"


def call(session: str, index: int, model: str = "claude-sonnet-5-5", **kwargs: object) -> ApiCall:
    fields: dict[str, object] = {
        "message_id": f"{session}-m{index}",
        "session_id": session,
        "request_id": None,
        "timestamp": START + timedelta(minutes=index),
        "model": model,
        "is_sidechain": False,
        "agent_id": None,
        "speed": None,
        "input_tokens": 1000,
        "output_tokens": 100,
        "cache_read_tokens": 0,
        "cache_write_5m_tokens": 0,
        "cache_write_1h_tokens": 0,
    }
    fields.update(kwargs)
    return ApiCall(**fields)  # type: ignore[arg-type]


def tool(
    index: int,
    name: str,
    result_bytes: int,
    *,
    path: str | None = None,
    program: str | None = None,
    failed: bool = False,
) -> ToolCall:
    return ToolCall(
        tool_use_id=f"t{index}",
        session_id=MAIN,
        message_id=f"{MAIN}-m{index}",
        timestamp=START + timedelta(minutes=index, seconds=1),
        tool_name=name,
        file_path=path,
        program=program,
        input_bytes=10,
        result_bytes=result_bytes,
        is_error=failed,
    )


def planted() -> Transcripts:
    """A main session of 12 calls with one case per tool rule, and an Opus subagent that wrote little."""
    tools = [tool(i, "Read", 4000, path="/repo/src/a.py") for i in range(3)]
    tools += [tool(i, "Bash", 400, program="pytest") for i in range(3, 6)]
    tools.append(tool(6, "Bash", 24576, program="cat"))
    tools += [tool(i, "Edit", 100, path="/repo/src/b.py", failed=True) for i in range(7, 12)]
    agent = [call(AGENT, i, "claude-opus-5-5", is_sidechain=True, agent_id="ag1", output_tokens=500) for i in range(2)]
    return Transcripts(
        api_calls=[call(MAIN, i) for i in range(12)] + agent,
        tool_calls=tools,
        sessions=[Session(MAIN, "alpha", None, None), Session(AGENT, "alpha", None, None)],
    )


def ledger(transcripts: Transcripts) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    write_ledger(con, transcripts)
    return con


@pytest.fixture
def hits() -> dict[str, WasteHit]:
    return {hit.rule: hit for hit in find_waste(ledger(planted()))}


class TestRules:
    def test_every_rule_fires_once(self, hits: dict[str, WasteHit]) -> None:
        assert sorted(hits) == sorted(CONFIG.fixes)

    def test_repeated_read_prices_the_third_read(self, hits: dict[str, WasteHit]) -> None:
        hit = hits["repeated_read"]
        assert (hit.session_id, hit.occurrences, hit.detail) == (MAIN, 3, "a.py")
        # 1000 tokens, written once and then read from the cache on the 8 calls after that.
        assert hit.wasted_usd == pytest.approx(1000 * (2.5 + 0.1 * 8) / 1e6)

    def test_test_reruns_prices_the_third_run(self, hits: dict[str, WasteHit]) -> None:
        hit = hits["test_reruns"]
        assert (hit.occurrences, hit.detail) == (3, "pytest")
        assert hit.wasted_usd == pytest.approx(100 * (2.5 + 0.1 * 5) / 1e6)

    def test_huge_output_prices_the_bytes_past_the_limit(self, hits: dict[str, WasteHit]) -> None:
        hit = hits["huge_output"]
        assert (hit.occurrences, hit.detail) == (1, "cat")
        assert hit.wasted_usd == pytest.approx(1024 * (2.5 + 0.1 * 4) / 1e6)

    def test_low_cache_hit_prices_the_shortfall(self, hits: dict[str, WasteHit]) -> None:
        hit = hits["low_cache_hit"]
        assert (hit.session_id, hit.occurrences, hit.detail) == (MAIN, 12, "0% cache reads")
        assert hit.wasted_usd == pytest.approx(6000 * (2.0 - 0.1) / 1e6)

    def test_error_loop_costs_every_call_after_the_first_failure(self, hits: dict[str, WasteHit]) -> None:
        hit = hits["error_loop"]
        assert (hit.occurrences, hit.detail) == (5, "Edit")
        assert hit.wasted_usd == pytest.approx(4 * (1000 * 2.0 + 100 * 10.0) / 1e6)

    def test_expensive_subagent_costs_the_gap_to_the_cheaper_model(self, hits: dict[str, WasteHit]) -> None:
        hit = hits["expensive_subagent"]
        assert (hit.session_id, hit.occurrences, hit.detail) == (AGENT, 2, "claude-opus-5-5")
        opus, sonnet = 1000 * 4.0 + 500 * 20.0, 1000 * 2.0 + 500 * 10.0
        assert hit.wasted_usd == pytest.approx(2 * (opus - sonnet) / 1e6)

    def test_nothing_fires_below_the_thresholds(self) -> None:
        transcripts = planted()
        transcripts.api_calls = transcripts.api_calls[:10] + [
            replace(c, output_tokens=5000) for c in transcripts.api_calls[12:]
        ]
        transcripts.tool_calls = [
            replace(t, is_error=t.tool_use_id != "t9", result_bytes=min(t.result_bytes or 0, 20480))
            for t in transcripts.tool_calls
            if t.tool_use_id not in {"t2", "t5"}
        ]
        assert find_waste(ledger(transcripts)) == []

    def test_a_success_in_between_breaks_an_error_loop(self) -> None:
        transcripts = planted()
        transcripts.tool_calls = [
            replace(t, is_error=t.tool_use_id != "t9") if t.tool_name == "Edit" else t for t in transcripts.tool_calls
        ]
        assert "error_loop" not in {hit.rule for hit in find_waste(ledger(transcripts))}

    def test_fast_subagent_calls_are_left_out(self) -> None:
        transcripts = planted()
        transcripts.api_calls = [replace(c, speed="fast") if c.is_sidechain else c for c in transcripts.api_calls]
        assert "expensive_subagent" not in {hit.rule for hit in find_waste(ledger(transcripts))}

    def test_an_unpriced_model_gives_hits_with_no_cost(self) -> None:
        transcripts = planted()
        transcripts.api_calls = [replace(c, model="claude-future-9") for c in transcripts.api_calls]
        found = {hit.rule: hit.wasted_usd for hit in find_waste(ledger(transcripts))}
        assert found["repeated_read"] == 0 and found["error_loop"] == 0
        assert "expensive_subagent" not in found


class TestWriteWaste:
    def test_writes_the_table_and_a_rerun_gives_the_same_rows(self) -> None:
        con = ledger(planted())
        write_waste(con)
        first = con.execute("SELECT * FROM waste_hits ORDER BY rule").fetchall()
        write_waste(con)
        assert con.execute("SELECT * FROM waste_hits ORDER BY rule").fetchall() == first
        assert len(first) == 6

    def test_detail_never_holds_a_full_path(self) -> None:
        con = ledger(planted())
        write_waste(con)
        details = [detail for (detail,) in con.execute("SELECT detail FROM waste_hits").fetchall()]
        assert not any("/" in detail or "\\" in detail for detail in details)
