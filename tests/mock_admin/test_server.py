"""The mock answers real HTTP requests with the real API's paths, headers and error shapes."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from app.lib.mock_admin.company import Company
from app.lib.mock_admin.server import CONFIG, serve

HEADERS = {"x-api-key": CONFIG.api_key, "anthropic-beta": CONFIG.beta}


@pytest.fixture(scope="module")
def base_url(company: Company) -> Iterator[str]:
    server = serve(company, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _get(url: str, headers: dict[str, str]) -> tuple[int, dict[str, object]]:
    try:
        with urlopen(Request(url, headers=headers), timeout=10) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


class TestServer:
    def test_wrong_key_is_401(self, base_url: str) -> None:
        status, body = _get(f"{base_url}/v1/organizations/users", {"x-api-key": "wrong"})
        assert status == 401 and body["error"] == {"type": "authentication_error", "message": "invalid x-api-key"}

    def test_non_ascii_key_is_401_not_a_dropped_connection(self, base_url: str) -> None:
        status, _ = _get(f"{base_url}/v1/organizations/users", {"x-api-key": "n\u00f8gle"})
        assert status == 401

    def test_refuses_to_listen_beyond_loopback(self, company: Company) -> None:
        with pytest.raises(ValueError, match="loopback"):
            serve(company, "0.0.0.0", 0)

    def test_users_page_with_after_id(self, base_url: str) -> None:
        _, first = _get(f"{base_url}/v1/organizations/users?limit=10", HEADERS)
        _, rest = _get(f"{base_url}/v1/organizations/users?limit=10&after_id={first['last_id']}", HEADERS)
        assert first["has_more"] is True and rest["has_more"] is False
        assert len(first["data"]) + len(rest["data"]) == 16

    def test_analytics_needs_the_beta_header(self, base_url: str) -> None:
        url = f"{base_url}/v1/organizations/analytics/usage?starting_at=2026-09-01T00:00:00Z"
        status, body = _get(url, {"x-api-key": CONFIG.api_key})
        assert status == 400 and "anthropic-beta" in body["error"]["message"]

    def test_cost_by_workspace(self, base_url: str) -> None:
        query = "starting_at=2026-09-01T00:00:00Z&ending_at=2026-10-01T00:00:00Z&group_by[]=workspace_id"
        status, body = _get(f"{base_url}/v1/organizations/analytics/cost?{query}", HEADERS)
        assert status == 200 and len(body["data"]) == 4

    def test_bad_query_is_400(self, base_url: str) -> None:
        status, body = _get(f"{base_url}/v1/organizations/analytics/cost?starting_at=yesterday", HEADERS)
        assert status == 400 and body["error"]["type"] == "invalid_request_error"

    def test_budgets_and_unknown_path(self, base_url: str) -> None:
        _, budgets = _get(f"{base_url}/mock/budgets", HEADERS)
        assert [b["name"] for b in budgets["data"]] == ["Platform", "Data Science", "Customer Support", "Growth"]
        status, _ = _get(f"{base_url}/v1/organizations/nothing", HEADERS)
        assert status == 404
