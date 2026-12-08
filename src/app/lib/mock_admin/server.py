"""Serve the synthetic company over HTTP, on localhost, with the real Admin API's paths, headers and errors.

Routes:
    GET /v1/organizations/me
    GET /v1/organizations/workspaces, /users, /api_keys     (limit and after_id paging)
    GET /v1/organizations/analytics/usage, /cost             (needs the analytics beta header)
    GET /mock/budgets                                        (mock only: the real API has no team budgets)

Every request needs `x-api-key` set to the configured placeholder key. Run it with `uv run mock-admin-api`.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from app.lib.mock_admin.analytics import LIMITS, Body, Endpoint, QueryError, report, timestamp
from app.lib.mock_admin.company import ApiKey, Company, User, Workspace, load_company
from app.lib.shared.settings import Strict, config_for


class ServerConfig(Strict):
    """Where the mock listens, the placeholder key it accepts and the analytics beta it expects."""

    host: str
    port: int
    api_key: str
    beta: str
    request_timeout_seconds: float


CONFIG = config_for(__name__, ServerConfig)


class ApiError(Exception):
    """An error response in the real API's shape: an HTTP status, an error type and a message."""

    def __init__(self, status: HTTPStatus, kind: str, message: str) -> None:
        """Keep the three parts the error body is built from."""
        super().__init__(message)
        self.status = status
        self.kind = kind
        self.message = message


def workspace_body(workspace: Workspace) -> Body:
    """A workspace as the Admin API lists it."""
    return {
        "id": workspace.id,
        "type": "workspace",
        "name": workspace.name,
        "created_at": timestamp(workspace.created_at),
        "archived_at": None,
    }


def user_body(user: User) -> Body:
    """A user as the Admin API lists it. The real API does not say which workspace a user works in."""
    return {
        "id": user.id,
        "type": "user",
        "email": user.email,
        "name": user.name,
        "role": "developer",
        "added_at": timestamp(user.added_at),
    }


def api_key_body(key: ApiKey) -> Body:
    """An API key as the Admin API lists it, with a made-up hint, since no secret exists."""
    return {
        "id": key.id,
        "type": "api_key",
        "name": key.name,
        "workspace_id": key.workspace_id,
        "created_at": timestamp(key.created_at),
        "created_by": {"id": key.created_by, "type": "user"},
        "partial_key_hint": "mock...0000",
        "status": "active",
    }


def list_page(items: Sequence[Body], params: dict[str, list[str]]) -> Body:
    """One page of a list endpoint, paged by `limit` and `after_id` like the real Admin API."""
    try:
        limit = int(params.get("limit", [str(LIMITS.default_limit)])[0])
    except ValueError as error:
        raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_request_error", "limit: not a whole number") from error
    if not 1 <= limit <= LIMITS.max_limit:
        raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_request_error", f"limit: between 1 and {LIMITS.max_limit}")
    start = 0
    if "after_id" in params:
        ids = [item["id"] for item in items]
        if params["after_id"][0] not in ids:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_request_error", "after_id: no such id")
        start = ids.index(params["after_id"][0]) + 1
    page = list(items[start : start + limit])
    return {
        "data": page,
        "has_more": start + limit < len(items),
        "first_id": page[0]["id"] if page else None,
        "last_id": page[-1]["id"] if page else None,
    }


def budgets_body(company: Company) -> Body:
    """The mock-only budget list: one monthly budget per workspace, in USD."""
    return {
        "data": [
            {"workspace_id": workspace.id, "name": workspace.name, "monthly_budget_usd": workspace.monthly_budget_usd}
            for workspace in company.workspaces
        ]
    }


def _check_key(headers: dict[str, str]) -> None:
    if not hmac.compare_digest(headers.get("x-api-key", "").encode(), CONFIG.api_key.encode()):
        raise ApiError(HTTPStatus.UNAUTHORIZED, "authentication_error", "invalid x-api-key")


def _check_beta(headers: dict[str, str]) -> None:
    betas = [beta.strip() for beta in headers.get("anthropic-beta", "").split(",")]
    if CONFIG.beta not in betas:
        raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_request_error", f"anthropic-beta: {CONFIG.beta} is required")


def route(company: Company, path: str, params: dict[str, list[str]], headers: dict[str, str], now: datetime) -> Body:
    """Answer one GET request, or raise the ApiError the real API would answer with.

    Args:
        company: The synthetic company to answer from.
        path: The URL path, without the query string.
        params: The parsed query string.
        headers: Request headers, with lower-case names.
        now: The current time, which the analytics endpoints use as the default end of the range.
    """
    _check_key(headers)
    lists: dict[str, Callable[[], list[Body]]] = {
        "/v1/organizations/workspaces": lambda: [workspace_body(w) for w in company.workspaces],
        "/v1/organizations/users": lambda: [user_body(u) for u in company.users],
        "/v1/organizations/api_keys": lambda: [api_key_body(k) for k in company.api_keys],
    }
    if path in lists:
        return list_page(lists[path](), params)
    if path == "/v1/organizations/me":
        return {"id": company.organization_id, "type": "organization", "name": company.name}
    if path == "/mock/budgets":
        return budgets_body(company)
    if path in ("/v1/organizations/analytics/usage", "/v1/organizations/analytics/cost"):
        _check_beta(headers)
        endpoint: Endpoint = "usage" if path.endswith("usage") else "cost"
        try:
            return report(company, params, endpoint, now)
        except QueryError as error:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid_request_error", str(error)) from error
    raise ApiError(HTTPStatus.NOT_FOUND, "not_found_error", f"no route for {path}")


def make_handler(company: Company) -> type[BaseHTTPRequestHandler]:
    """A request handler bound to one company, so tests can serve their own."""

    class Handler(BaseHTTPRequestHandler):
        timeout = CONFIG.request_timeout_seconds

        def do_GET(self) -> None:
            url = urlsplit(self.path)
            headers = {name.lower(): value for name, value in self.headers.items()}
            try:
                status, body = HTTPStatus.OK, route(company, url.path, parse_qs(url.query), headers, datetime.now(UTC))
            except ApiError as error:
                status, body = error.status, {"type": "error", "error": {"type": error.kind, "message": error.message}}
            except Exception as error:
                # A bug in the mock still answers in the API's error shape, so the client sees it instead of a reset.
                status, body = (
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"type": "error", "error": {"type": "api_error", "message": repr(error)}},
                )
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            """Keep request lines out of the console; the mock has nothing worth logging."""

    return Handler


def serve(company: Company, host: str, port: int) -> ThreadingHTTPServer:
    """A server for the company, bound but not yet running. Port 0 picks a free port.

    Raises:
        ValueError: If the host is not a loopback address: the mock has a public placeholder key.
    """
    if not ipaddress.ip_address(host).is_loopback:
        raise ValueError(f"The mock only listens on loopback addresses, not {host}")
    return ThreadingHTTPServer((host, port), make_handler(company))


def main() -> None:
    """Entry point for `uv run mock-admin-api`: build the company and serve it until Ctrl+C."""
    server = serve(load_company(), CONFIG.host, CONFIG.port)
    print(f"Mock Admin API on http://{CONFIG.host}:{CONFIG.port} (x-api-key: {CONFIG.api_key}). Ctrl+C stops it.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
