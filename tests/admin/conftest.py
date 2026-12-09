"""A running mock Admin API for the client tests, on a free port, with the client pointed at it."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest

from app.lib.admin.client import CONFIG
from app.lib.mock_admin.company import Company, load_company
from app.lib.mock_admin.server import serve


@pytest.fixture(scope="session")
def company() -> Company:
    return load_company()


@pytest.fixture(scope="session")
def mock_url(company: Company) -> Iterator[str]:
    server = serve(company, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(CONFIG.base_urls, "mock", url)
        yield url
    server.shutdown()
    server.server_close()
