from fastapi.testclient import TestClient

from lambda_function import app
from models.user import UserModel
from tools.permissions import get_current_user


def _customer_user() -> UserModel:
    return UserModel(
        user_id="customer-1",
        username="customer",
        password_hash="test-hash",
        role="customer",
    )


def test_unauthenticated_pages_redirect_to_login() -> None:
    with TestClient(app) as client:
        for path in ("/products", "/customers", "/whatsapp/quotation"):
            response = client.get(
                path,
                headers={"accept": "text/html"},
                follow_redirects=False,
            )

            assert response.status_code == 303
            assert response.headers["location"] == "/"


def test_api_authentication_failure_remains_401() -> None:
    with TestClient(app) as client:
        response = client.get("/products", headers={"accept": "application/json"})

    assert response.status_code == 401


def test_forbidden_pages_redirect_to_shop() -> None:
    app.dependency_overrides[get_current_user] = _customer_user
    try:
        with TestClient(app) as client:
            response = client.get(
                "/products",
                headers={"accept": "text/html"},
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 303
    assert response.headers["location"] == "/shop/all"


def test_api_permission_failure_remains_403() -> None:
    app.dependency_overrides[get_current_user] = _customer_user
    try:
        with TestClient(app) as client:
            response = client.get(
                "/products",
                headers={"accept": "application/json"},
            )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 403
