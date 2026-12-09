"""The client reads the mock over real HTTP: paging, chunking, parsing, retries and errors."""

from __future__ import annotations

import io
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime
from email.message import Message
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError

import pytest
from pydantic import SecretStr

from app.lib.admin.client import (
    AdminApiError,
    AdminSecrets,
    Connection,
    CostPage,
    Organization,
    UsagePage,
    _parse,
    _wait_seconds,
    analytics,
    chunks,
    connect,
    get_json,
    read_company,
    workspaces,
)
from app.lib.mock_admin.company import Company


class TestChunks:
    def test_a_long_range_is_split_at_31_days(self) -> None:
        parts = list(chunks(date(2026, 6, 1), date(2026, 8, 15)))
        assert [p[0].date() for p in parts] == [date(2026, 6, 1), date(2026, 7, 2), date(2026, 8, 2)]
        assert parts[-1][1] == datetime(2026, 8, 15, tzinfo=UTC)

    def test_an_empty_range_has_no_chunks(self) -> None:
        assert list(chunks(date(2026, 6, 1), date(2026, 6, 1))) == []


class TestConnect:
    def test_real_without_a_key_says_where_to_put_it(self) -> None:
        with pytest.raises(SystemExit, match="ANTHROPIC_ADMIN_KEY"):
            connect("real", AdminSecrets(_env_file=None, anthropic_admin_key=None))

    def test_real_key_is_kept_secret(self) -> None:
        conn = connect("real", AdminSecrets(_env_file=None, anthropic_admin_key=SecretStr("sk-ant-admin-x")))
        assert "sk-ant-admin-x" not in repr(conn) and conn.base_url.startswith("https://")


class TestAgainstTheMock:
    def test_workspaces_page_through(self, mock_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("app.lib.admin.client.CONFIG.page_limit", 3)
        assert [w.name for w in workspaces(connect("mock"))] == [
            "Platform",
            "Data Science",
            "Customer Support",
            "Growth",
        ]

    def test_analytics_pages_add_up_to_one_big_page(self, mock_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
        conn = connect("mock")
        whole = analytics(conn, "cost", CostPage, date(2026, 9, 1), date(2026, 9, 4))
        monkeypatch.setattr("app.lib.admin.client.CONFIG.page_limit", 7)
        paged = analytics(conn, "cost", CostPage, date(2026, 9, 1), date(2026, 9, 4))
        assert len(paged) > len(whole) == 1
        assert sorted(r.model_dump_json() for p in paged for r in p.data) == sorted(
            r.model_dump_json() for p in whole for r in p.data
        )

    def test_read_company(self, mock_url: str, company: Company) -> None:
        data = read_company(connect("mock"), date(2026, 9, 1), date(2026, 9, 3))
        assert data.organization.id == company.organization_id
        assert set(data.budgets.values()) == {1800, 1500, 1000, 450}
        assert {row.starting_at.date() for row in data.usage} == {date(2026, 9, 1), date(2026, 9, 2)}
        users = [r for r in data.usage if r.group.actor and r.group.actor.type == "user_actor"]
        assert users and all(r.group.actor and r.group.actor.user_id for r in users)
        assert data.refreshed_at is not None

    def test_an_error_answer_raises_with_the_api_message(self, mock_url: str) -> None:
        conn = Connection("mock", mock_url, SecretStr("wrong"))
        with pytest.raises(AdminApiError, match="401 authentication_error"):
            analytics(conn, "usage", UsagePage, date(2026, 9, 1), date(2026, 9, 2))


class TestRetries:
    def test_rate_limit_is_retried_then_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []

        class Ok(io.BytesIO):
            def __enter__(self) -> Ok:
                return self

        def fake_urlopen(request: object, timeout: float) -> Ok:
            calls.append("x")
            if len(calls) < 3:
                headers = Message()
                headers["retry-after"] = "0"
                raise HTTPError("u", 429, "Too Many Requests", headers, io.BytesIO(b"{}"))
            return Ok(b'{"ok": true}')

        monkeypatch.setattr("app.lib.admin.client._OPENER.open", fake_urlopen)
        conn = Connection("real", "https://example.invalid", SecretStr("k"))
        assert get_json(conn, "/x", []) == b'{"ok": true}' and len(calls) == 3

    def test_retries_run_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def always_busy(request: object, timeout: float) -> None:
            raise HTTPError("u", 529, "Overloaded", Message(), io.BytesIO(b"not json"))

        monkeypatch.setattr("app.lib.admin.client._OPENER.open", always_busy)
        monkeypatch.setattr("app.lib.admin.client.CONFIG.backoff_seconds", 0)
        with pytest.raises(AdminApiError, match="529 Overloaded"):
            get_json(Connection("real", "https://example.invalid", SecretStr("k")), "/x", [])

    @pytest.mark.parametrize("header", ["-1", "nan", "inf", "soon"])
    def test_odd_retry_after_falls_back_to_backoff(self, header: str) -> None:
        headers = Message()
        headers["retry-after"] = header
        error = HTTPError("u", 429, "Too Many Requests", headers, io.BytesIO(b""))
        assert _wait_seconds(error, 1) == pytest.approx(4.0)


@pytest.fixture
def redirecting_server() -> Iterator[tuple[str, list[str]]]:
    """A server that redirects every request, and a second one that records any key it receives."""
    received: list[str] = []

    class Catch(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            received.append(self.headers.get("x-api-key", ""))
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            """Quiet."""

    catcher = HTTPServer(("127.0.0.1", 0), Catch)

    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(307)
            self.send_header("location", f"http://127.0.0.1:{catcher.server_address[1]}/x")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            """Quiet."""

    redirect = HTTPServer(("127.0.0.1", 0), Redirect)
    for server in (catcher, redirect):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{redirect.server_address[1]}", received
    for server in (catcher, redirect):
        server.shutdown()
        server.server_close()


class TestKeyAndDataSafety:
    def test_redirects_are_refused_so_the_key_stays_put(self, redirecting_server: tuple[str, list[str]]) -> None:
        url, received = redirecting_server
        with pytest.raises(AdminApiError, match="307"):
            get_json(Connection("real", url, SecretStr("sk-ant-admin-secret")), "/v1/organizations/me", [])
        assert received == []

    def test_a_bad_answer_does_not_echo_its_content(self) -> None:
        with pytest.raises(AdminApiError) as raised:
            _parse(Organization, b'{"id": "x", "email_address": "someone@example.com"}', "/me")
        assert "example.com" not in str(raised.value) and "name" in str(raised.value)
