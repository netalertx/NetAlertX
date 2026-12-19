import sys
from pathlib import Path

import pytest

# The suite normally runs inside the container image, where the code is
# mounted at /app. Fall back to the checkout root so the module imports
# work when the tests run straight from a clone.
INSTALL_PATH = "/app"
if not Path(INSTALL_PATH, "server").is_dir():
    INSTALL_PATH = str(Path(__file__).resolve().parents[2])

sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from api_server.graphql_helpers import (  # noqa: E402 [flake8 lint suppression]
    _DEFAULT_LIMIT,
    _MAX_LIMIT,
    apply_common_pagination,
)


class _Options:
    """Minimal stand-in for a GraphQL input object.

    Every field is optional in the schema, so the resolver can receive any
    subset of them. Tests below pass only what the case needs.
    """

    def __init__(self, **kwargs):
        self.page = kwargs.get("page")
        self.limit = kwargs.get("limit")
        self.sort = kwargs.get("sort", [])
        self.search = kwargs.get("search")
        self.filters = kwargs.get("filters")


def _rows(n):
    return [{"rowid": i, "devName": f"dev{i}"} for i in range(1, n + 1)]


def test_limit_without_page_still_paginates():
    """A client that sends only `limit` asks for the first N rows.

    The documented contract lists `limit` as "number of results per page"
    and does not require `page`. Before this fix the pagination branch was
    skipped when `page` was absent, so the whole table came back.
    """
    data, total = apply_common_pagination(_rows(40), _Options(limit=10))

    assert len(data) == 10
    assert total == 40


def test_page_without_limit_uses_default_limit():
    """`page` alone must not return the whole table either."""
    data, total = apply_common_pagination(_rows(250), _Options(page=2))

    assert len(data) == _DEFAULT_LIMIT
    assert total == 250


def test_no_pagination_options_returns_everything():
    """No options at all keeps the previous behaviour."""
    data, total = apply_common_pagination(_rows(40), _Options())

    assert len(data) == 40
    assert total == 40


def test_limit_is_capped_at_max():
    """`limit` above the hard cap is clamped, not honoured."""
    data, _ = apply_common_pagination(_rows(1500), _Options(page=1, limit=5000))

    assert len(data) == _MAX_LIMIT


def test_limit_zero_returns_empty_page():
    """`limit: 0` is an explicit request for no rows, not a missing value."""
    data, total = apply_common_pagination(_rows(40), _Options(page=1, limit=0))

    assert data == []
    assert total == 40


@pytest.mark.parametrize("limit", [-5, -1, -1000])
def test_negative_limit_is_clamped_to_zero(limit):
    """A negative limit must not become a slice from the end.

    `data[0:-5]` returns everything except the last five rows, which is more
    than the documented maximum and the opposite of what the caller asked for.
    """
    data, total = apply_common_pagination(_rows(1500), _Options(limit=limit))

    assert data == []
    assert total == 1500


def test_negative_limit_with_page_is_also_clamped():
    """The page + limit path had the same gap before this change."""
    data, _ = apply_common_pagination(_rows(1500), _Options(page=2, limit=-5))

    assert data == []


@pytest.mark.parametrize("page", [-5, 0])
def test_page_below_one_is_clamped_to_first_page(page):
    """Negative or zero page numbers fall back to page 1."""
    data, _ = apply_common_pagination(_rows(40), _Options(page=page, limit=10))

    assert len(data) == 10
    assert data[0]["rowid"] == 1


def test_total_count_reflects_unpaginated_size():
    """`count` reports the full result size, not the page size."""
    data, total = apply_common_pagination(_rows(40), _Options(page=3, limit=10))

    assert len(data) == 10
    assert total == 40
