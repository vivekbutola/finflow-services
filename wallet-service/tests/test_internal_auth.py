import os
from unittest.mock import patch

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.api.v1.dependencies import require_internal_service
from app.core.config import Settings, settings
from app.core.security import verify_internal_api_key


TEST_API_KEY = "a" * 64
API_KEY_VARIABLE = "WALLET_SERVICE_INTERNAL_API_KEY"


@pytest.fixture
def internal_api_key(monkeypatch):
    """Use dummy credentials instead of the actual API key."""

    monkeypatch.setattr(
        settings,
        API_KEY_VARIABLE,
        SecretStr(TEST_API_KEY),
    )

    return TEST_API_KEY


@pytest.fixture
def internal_client(internal_api_key):
    """Create an isolated FastAPI application for authentication tests."""

    test_app = FastAPI()

    @test_app.get(
        "/internal/test",
        dependencies=[Depends(require_internal_service)],
    )
    def internal_test():
        return {"status": "authenticated"}

    with TestClient(test_app) as client:
        yield client


# ---------- API key validation ----------


@pytest.mark.parametrize(
    "provided_key, expected",
    [
        (TEST_API_KEY, True),
        ("incorrect-api-key", False),
        ("", False),
        (TEST_API_KEY[:-1], False),
        ("b" * 64, False),
    ],
)
def test_verify_internal_api_key(
    internal_api_key,
    provided_key,
    expected,
):
    assert verify_internal_api_key(provided_key) is expected


# ---------- HTTP authentication ----------


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Internal-Api-Key": ""},
        {"X-Internal-Api-Key": "incorrect-key"},
        {"X-Internal-Api-Key": TEST_API_KEY[:-1]},
        {"X-Internal-Api-Key": "b" * 64},
        {"Authorization": "Bearer example-token"},
    ],
)
def test_reject_unauthorized_requests(
    internal_client,
    headers,
):
    response = internal_client.get(
        "/internal/test",
        headers=headers,
    )

    assert response.status_code == 401
    assert response.json()["detail"] == (
        "Invalid or missing internal service credentials"
    )


def test_accept_authorized_request(
    internal_client,
    internal_api_key,
):
    response = internal_client.get(
        "/internal/test",
        headers={
            "X-Internal-Api-Key": internal_api_key,
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "authenticated",
    }


# ---------- Configuration validation ----------


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {API_KEY_VARIABLE: ""},
        {API_KEY_VARIABLE: "short-key"},
    ],
)
def test_reject_invalid_api_key_configuration(overrides):
    with patch.dict(os.environ, {}, clear=True):
        with pytest.raises(ValidationError) as exc:
            Settings(
                _env_file=None,
                DATABASE_URL=(
                    "postgresql+asyncpg://test:test@localhost/test"
                ),
                JWT_SECRET_KEY="x" * 64,
                **overrides,
            )

    assert any(
        error["loc"] == (API_KEY_VARIABLE,)
        for error in exc.value.errors()
    )


def test_accept_valid_api_key_configuration():
    with patch.dict(os.environ, {}, clear=True):
        test_settings = Settings(
            _env_file=None,
            DATABASE_URL=(
                "postgresql+asyncpg://test:test@localhost/test"
            ),
            JWT_SECRET_KEY="x" * 64,
            WALLET_SERVICE_INTERNAL_API_KEY=TEST_API_KEY,
        )

    assert (
        test_settings.WALLET_SERVICE_INTERNAL_API_KEY
        .get_secret_value()
        == TEST_API_KEY
    )
