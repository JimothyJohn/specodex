"""
Product type API contract tests for all supported types.

Extends the basic staging tests to verify every product type works through
the full API surface. Guards against the case where a new type is added
to the config but missing from routes/DB/search.

Requires API_BASE_URL environment variable.
Run: API_BASE_URL=http://localhost:3001 uv run pytest tests/staging/test_product_types.py -v
"""

import json
import os
import sys
from contextlib import contextmanager
import pytest
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


BASE_URL = os.environ.get("API_BASE_URL", "http://localhost:3001")

HARDWARE_TYPES = ["motor", "drive", "gearhead", "robot_arm"]


def api_request(
    method: str, path: str, body: dict | None = None
) -> tuple[int, dict | None]:
    url = f"{BASE_URL}{path}"
    data = json.dumps(body).encode() if body else None
    headers = {"Content-Type": "application/json"} if body else {}

    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=10) as resp:
            text = resp.read().decode()
            try:
                return resp.status, json.loads(text)
            except json.JSONDecodeError:
                return resp.status, None
    except HTTPError as e:
        text = e.read().decode()
        try:
            return e.code, json.loads(text)
        except json.JSONDecodeError:
            return e.code, None


def _find_product_ids(part_number: str) -> list[tuple[str, str]]:
    """(product_id, product_type) of every row whose part_number matches exactly."""
    status, body = api_request(
        "GET", f"/api/v1/search?{urlencode({'q': part_number, 'limit': 50})}"
    )
    assert status == 200, f"search for {part_number} failed: {status} {body}"
    return [
        (r["product_id"], r["product_type"])
        for r in body["data"]
        if r.get("part_number") == part_number
    ]


@contextmanager
def cleanup_product(part_number: str):
    """Delete every row created under ``part_number`` when the block exits.

    Runs even if an assertion inside the block fails. On a clean block at least
    one row must be found and every delete must succeed, and a follow-up search
    must no longer return the part number. If the block already failed, a
    cleanup problem is reported to stderr instead of masking the original
    failure.
    """
    try:
        yield
    finally:
        failing = sys.exc_info()[0] is not None
        try:
            found = _find_product_ids(part_number)
            for pid, ptype in found:
                path = f"/api/products/{quote(pid, safe='')}?type={ptype}"
                status, body = api_request("DELETE", path)
                if not failing:
                    assert status == 200, f"delete {pid} failed: {status} {body}"
            if not failing:
                assert found, f"{part_number} was not found, nothing to delete"
                assert _find_product_ids(part_number) == [], (
                    f"{part_number} still present after delete"
                )
        except Exception as exc:
            if not failing:
                raise
            print(f"CLEANUP LEAK: {part_number}: {exc!r}", file=sys.stderr)


@contextmanager
def cleanup_datasheet(url: str, product_type: str):
    """Delete the datasheet created for ``url`` when the block exits.

    The id is not known until POST returns, so the block receives a dict that
    the test fills with ``id`` on 201. Runs even if an assertion fails; falls
    back to looking the row up by URL so a failure after create still cleans up.
    """
    state: dict = {}
    try:
        yield state
    finally:
        failing = sys.exc_info()[0] is not None
        ds_id = state.get("id")
        if ds_id is None:
            _, listing = api_request("GET", "/api/datasheets")
            for row in (listing or {}).get("data", []):
                if row.get("url") == url:
                    ds_id = row.get("datasheet_id")
        if ds_id is not None:
            path = f"/api/datasheets/{quote(ds_id, safe='')}?type={product_type}"
            status, body = api_request("DELETE", path)
            if failing:
                if status != 200:
                    print(
                        f"CLEANUP LEAK: DELETE {path} -> {status} {body}",
                        file=sys.stderr,
                    )
            else:
                assert status == 200, (
                    f"delete datasheet {ds_id} failed: {status} {body}"
                )
                status, body = api_request("GET", "/api/datasheets")
                assert status == 200
                assert all(
                    r.get("datasheet_id") != ds_id and r.get("url") != url
                    for r in body["data"]
                ), f"datasheet {ds_id} still listed after delete"


def _server_mode() -> str:
    try:
        req = Request(f"{BASE_URL}/health")
        with urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read().decode())
            return body.get("mode", "unknown")
    except Exception:
        return "unknown"


requires_admin = pytest.mark.skipif(
    _server_mode() == "public",
    reason="Server is in public (read-only) mode",
)


def _has_route(path: str) -> bool:
    """Check if a route exists on the running server (not 404)."""
    try:
        status, _ = api_request("GET", path)
        return status != 404
    except Exception:
        return False


requires_search = pytest.mark.skipif(
    not _has_route("/api/v1/search"),
    reason="Server does not have /api/v1/search route (stale build)",
)

requires_openapi = pytest.mark.skipif(
    not _has_route("/api/openapi.json"),
    reason="Server does not have /api/openapi.json route (stale build)",
)


# =================== List Products Per Type ===================


@pytest.mark.integration
class TestListProductsByType:
    """GET /api/products?type=<type> works for all types."""

    @pytest.mark.parametrize("product_type", HARDWARE_TYPES)
    def test_list_returns_200(self, product_type: str):
        status, body = api_request("GET", f"/api/products?type={product_type}")
        assert status == 200
        assert body["success"] is True
        assert isinstance(body["data"], list)

    def test_list_all_returns_200(self):
        status, body = api_request("GET", "/api/products")
        assert status == 200
        assert body["success"] is True


# =================== Search Per Type ===================


@requires_search
@pytest.mark.integration
class TestSearchByType:
    """GET /api/v1/search?type=<type> works for all types."""

    @pytest.mark.parametrize("product_type", HARDWARE_TYPES)
    def test_search_by_type(self, product_type: str):
        status, body = api_request("GET", f"/api/v1/search?type={product_type}")
        assert status == 200
        assert body["success"] is True
        assert isinstance(body["data"], list)
        assert "count" in body

    def test_search_with_text_query(self):
        status, body = api_request("GET", "/api/v1/search?q=test")
        assert status == 200
        assert body["success"] is True

    def test_search_with_where_filter(self):
        # `>` is RFC 3986 reserved — CloudFront 400s an unencoded query.
        qs = urlencode({"type": "motor", "where": "rated_power>=0"})
        status, body = api_request("GET", f"/api/v1/search?{qs}")
        assert status == 200
        assert body["success"] is True

    def test_search_with_sort(self):
        status, body = api_request(
            "GET", "/api/v1/search?type=motor&sort=rated_power:desc"
        )
        assert status == 200
        assert body["success"] is True

    def test_search_rejects_invalid_type(self):
        status, body = api_request("GET", "/api/v1/search?type=invalid_type")
        assert status == 400
        assert body["success"] is False

    def test_search_respects_limit(self):
        status, body = api_request("GET", "/api/v1/search?limit=1")
        assert status == 200
        assert body["count"] <= 1


# =================== Categories Include All Types ===================


@pytest.mark.integration
class TestCategoriesCoverage:
    """Categories endpoint reflects all product types with data."""

    def test_categories_returns_list(self):
        status, body = api_request("GET", "/api/products/categories")
        assert status == 200
        assert isinstance(body["data"], list)

    def test_category_objects_have_required_fields(self):
        status, body = api_request("GET", "/api/products/categories")
        assert status == 200
        for cat in body["data"]:
            assert "type" in cat
            assert "count" in cat
            assert "display_name" in cat


# =================== CRUD Lifecycle Per Type ===================


@pytest.mark.integration
class TestCRUDLifecycle:
    """Create and delete a product for each type (admin mode only)."""

    @requires_admin
    @pytest.mark.parametrize("product_type", HARDWARE_TYPES)
    def test_create_product(self, product_type: str):
        part_number = f"E2E-{uuid4().hex[:8]}"
        product = {
            "product_type": product_type,
            "product_name": f"E2E Test {product_type}",
            "manufacturer": "E2ETestCorp",
            "part_number": part_number,
        }
        with cleanup_product(part_number):
            status, body = api_request("POST", "/api/products", product)
            assert status == 201, f"Failed to create {product_type}: {body}"
            assert body["success"] is True


# =================== Summary Endpoint ===================


@pytest.mark.integration
class TestSummaryCompleteness:
    """Summary counts include dynamic type counts."""

    def test_summary_has_total(self):
        status, body = api_request("GET", "/api/products/summary")
        assert status == 200
        assert "total" in body["data"]
        assert isinstance(body["data"]["total"], int)

    def test_summary_total_is_nonnegative(self):
        status, body = api_request("GET", "/api/products/summary")
        assert status == 200
        assert body["data"]["total"] >= 0


# =================== Datasheets Endpoint ===================


@pytest.mark.integration
class TestDatasheetsEndpoint:
    def test_list_datasheets(self):
        status, body = api_request("GET", "/api/datasheets")
        assert status == 200
        assert isinstance(body["data"], list)

    @requires_admin
    def test_create_datasheet(self):
        url = f"https://example.com/e2e-{uuid4().hex[:8]}.pdf"
        ds = {
            "url": url,
            "product_type": "motor",
            "product_name": "E2E Test Datasheet",
        }
        with cleanup_datasheet(url, "motor") as created:
            status, body = api_request("POST", "/api/datasheets", ds)
            assert status == 201, f"Failed to create datasheet: {body}"
            created["id"] = body["data"]["datasheet_id"]


# =================== OpenAPI Spec ===================


@requires_openapi
@pytest.mark.integration
class TestOpenAPISpec:
    """OpenAPI spec is served and valid."""

    def test_openapi_returns_json(self):
        status, body = api_request("GET", "/api/openapi.json")
        assert status == 200
        assert body is not None
        assert body.get("openapi", "").startswith("3.")

    def test_openapi_has_search_path(self):
        status, body = api_request("GET", "/api/openapi.json")
        assert status == 200
        assert "/api/v1/search" in body.get("paths", {})

    def test_openapi_has_products_path(self):
        status, body = api_request("GET", "/api/openapi.json")
        assert status == 200
        assert "/api/products" in body.get("paths", {})
