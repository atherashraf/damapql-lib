from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.damapql.config_registry.aoi.base import AOIIdentity

from app.damapql.auth.models import UserInfo
import app.damapql.auth.routers as auth_router_module


def _fake_user(**overrides):
    data = dict(
        id=1,
        username="ather",
        is_superuser=False,
        is_staff=True,
        roles=["app_manager"],
        organization="Digital Arz",
        department="survey",
        is_active=True,
        is_verified=True,
        name="Ather",
        email="ather@example.com",
        contact="123",
    )
    data.update(overrides)
    return UserInfo(**data)


def test_swagger_login_success(client, monkeypatch):
    fake_user = _fake_user()

    monkeypatch.setattr(auth_router_module.User, "get_user_info", lambda username: fake_user, raising=False)
    monkeypatch.setattr(auth_router_module.User, "get_password", lambda username: "encrypted", raising=False)
    monkeypatch.setattr(auth_router_module.AuthUtils, "verify_password", lambda raw, enc: True)
    monkeypatch.setattr(auth_router_module.AuthUtils, "create_access_token", lambda username: "access-token")

    response = client.post(
        "/auth/swagger",
        data={"username": "ather", "password": "secret"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["access_token"] == "access-token"
    assert data["token_type"] == "bearer"


def test_swagger_login_invalid_username(client, monkeypatch):
    monkeypatch.setattr(auth_router_module.User, "get_user_info", lambda username: None, raising=False)

    response = client.post(
        "/auth/swagger",
        data={"username": "wrong", "password": "secret"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == auth_router_module.INVALID_CREDENTIALS


def test_swagger_login_invalid_password(client, monkeypatch):
    fake_user = _fake_user()

    monkeypatch.setattr(auth_router_module.User, "get_user_info", lambda username: fake_user, raising=False)
    monkeypatch.setattr(auth_router_module.User, "get_password", lambda username: "encrypted", raising=False)
    monkeypatch.setattr(auth_router_module.AuthUtils, "verify_password", lambda raw, enc: False)

    response = client.post(
        "/auth/swagger",
        data={"username": "ather", "password": "wrong"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == auth_router_module.INVALID_CREDENTIALS


def test_login_json_success(client, monkeypatch):
    fake_user = _fake_user()
    monkeypatch.setattr(auth_router_module.UserAOIService, "attach", lambda user: user)

    monkeypatch.setattr(auth_router_module.User, "get_user_info", lambda username: fake_user, raising=False)
    monkeypatch.setattr(auth_router_module.User, "get_password", lambda username: "encrypted", raising=False)
    monkeypatch.setattr(auth_router_module.User, "update_login_status", lambda username: None, raising=False)
    monkeypatch.setattr(auth_router_module.AuthUtils, "verify_password", lambda raw, enc: True)
    monkeypatch.setattr(auth_router_module.AuthUtils, "create_access_token", lambda username: "access-token")
    monkeypatch.setattr(auth_router_module.AuthUtils, "create_refresh_token", lambda username: "refresh-token")

    response = client.post(
        "/auth/jwt/login/json",
        json={"username": "ather", "password": "secret"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["token"]["accessToken"] == "access-token"
    assert data["token"]["refreshToken"] == "refresh-token"
    assert data["userInfo"]["username"] == "ather"
    assert data["userInfo"]["organization"] == "Digital Arz"
    assert data["userInfo"]["department"] == "survey"

def test_verify_token_success(client, monkeypatch):
    monkeypatch.setattr(auth_router_module.AuthUtils, "decode_token", lambda token: {"sub": "ather"})

    response = client.post("/auth/jwt/token/verify", json={"token": "valid-token"})
    assert response.status_code == 200
    assert response.json()["detail"] == "Token is valid"


def test_verify_token_invalid(client, monkeypatch):
    def raise_error(token):
        from jwt import InvalidTokenError
        raise InvalidTokenError("bad token")

    monkeypatch.setattr(auth_router_module.AuthUtils, "decode_token", raise_error)

    response = client.post("/auth/jwt/token/verify", json={"token": "invalid-token"})
    assert response.status_code == 401
    assert "invalid or expired token" in response.json()["detail"].lower()

@pytest.fixture
def discovery_env(monkeypatch):
    # Isolated router: no application startup or real database.
    app = FastAPI()
    app.include_router(auth_router_module.auth_router, prefix="/auth")
    caller = _fake_user(roles=["district_manager"])
    app.dependency_overrides[auth_router_module.AuthUtils.get_current_user] = lambda: caller
    session = MagicMock()
    query = session.query.return_value.options.return_value.filter.return_value.order_by.return_value
    query.all.return_value = []
    manager = MagicMock()
    manager.__enter__.return_value = session
    monkeypatch.setattr(auth_router_module.User, "managed_session", lambda: manager)
    identity = Mock()
    monkeypatch.setattr(auth_router_module.UserAOIService, "get_identity", identity)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, caller=caller, query=query, identity=identity, session=session)


def test_users_by_role_returns_aoi_identity(discovery_env):
    env = discovery_env
    identities = [AOIIdentity("district", 10, "Gujrat"), AOIIdentity("unrestricted"), AOIIdentity()]
    users = []
    for i in range(3):
        info = _fake_user(id=i+10, username=f"surveyor_{i}")
        users.append(SimpleNamespace(id=info.id, username=info.username, profile=None, to_object=lambda info=info: info))
    env.query.all.return_value = users
    env.identity.side_effect = identities
    response = env.client.get("/auth/users/by-role", params={"role": " SURVEYOR "})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == "surveyor"
    assert len(body["users"]) == 3
    for row, identity in zip(body["users"], identities):
        assert row["aoi_level"] == identity.aoi_level
        assert row["aoi_id"] == identity.aoi_id
        assert row["aoi_name"] == identity.aoi_name
        assert row["profile_name"] == row["username"]
    assert env.identity.call_count == 3


def test_users_by_role_empty_result(discovery_env):
    env = discovery_env
    response = env.client.get("/auth/users/by-role", params={"role": "surveyor"})
    assert response.status_code == 200
    assert response.json() == {"role": "surveyor", "users": []}
    env.identity.assert_not_called()


def test_users_by_role_blank_role(discovery_env):
    env = discovery_env
    response = env.client.get("/auth/users/by-role", params={"role": "  "})
    assert response.status_code == 400
    env.session.query.assert_not_called()


@pytest.mark.parametrize("field", ["is_active", "is_verified"])
def test_users_by_role_rejects_ineligible_caller(discovery_env, field):
    env = discovery_env
    setattr(env.caller, field, False)
    response = env.client.get("/auth/users/by-role", params={"role": "surveyor"})
    assert response.status_code == 403
    env.session.query.assert_not_called()
