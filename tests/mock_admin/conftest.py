"""One synthetic company for every mock Admin API test, built once because it takes about a second."""

from __future__ import annotations

import pytest

from app.lib.mock_admin.company import Company, load_company


@pytest.fixture(scope="session")
def company() -> Company:
    return load_company()
