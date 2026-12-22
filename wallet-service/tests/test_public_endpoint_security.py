import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import auth_headers


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/wallet/credit",
        "/api/v1/wallet/debit",
    ],
)
def test_unsafe_public_routes_are_not_registered(path):
    """Prevent accidental registration of unsafe public routes."""

    registered_routes = {
        route.path
        for route in app.routes
    }

    assert path not in registered_routes


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/wallet/credit",
        "/api/v1/wallet/debit",
    ],
)
@pytest.mark.parametrize(
    "authenticated",
    [False, True],
    ids=["unauthenticated", "authenticated"],
)
def test_public_balance_operations_are_unavailable(
    path,
    authenticated,
):
    """Users must not directly modify wallet balances."""

    headers = auth_headers() if authenticated else {}

    client = TestClient(app)

    try:
        response = client.post(
            path,
            headers=headers,
            json={
                "amount": "100.00",
                "reference_id": "security-regression-test",
            },
        )
    finally:
        client.close()

    assert response.status_code == 404


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/api/v1/wallet"),
        ("POST", "/api/v1/wallet/create"),
        ("POST", "/api/v1/wallet/freeze"),
        ("POST", "/api/v1/wallet/unfreeze"),
        ("POST", "/api/v1/wallet/close"),
    ],
)
def test_expected_public_wallet_routes_are_registered(
    method,
    path,
):
    """Ensure legitimate wallet routes remain registered."""

    registered_routes = {
        (route_method, route.path)
        for route in app.routes
        for route_method in getattr(route, "methods", set())
    }

    assert (method, path) in registered_routes
