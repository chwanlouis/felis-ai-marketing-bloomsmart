from fastapi.testclient import TestClient
import pytest

from lambda_function import app
from models.user import UserModel
from repository.product import product_repository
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
            assert response.headers["location"] == "/login"


def test_shop_catalog_is_public_but_cart_requires_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        product_repository,
        "list_products",
        lambda: [
            {
                "id": "public-product",
                "cn_name": "公開產品",
                "en_name": "Public product",
                "price": "10",
                "unit": "件",
                "product_description": "",
                "photo_url": "",
                "product_type": "",
                "is_suspend": False,
            }
        ],
    )

    with TestClient(app) as client:
        catalog_response = client.get("/shop/all", follow_redirects=False)
        cart_response = client.get("/shop/cart", follow_redirects=False)

    assert catalog_response.status_code == 200
    assert "公開產品" in catalog_response.text
    assert "登入後購物" in catalog_response.text
    assert "登入後購買" in catalog_response.text
    assert cart_response.status_code == 303
    assert cart_response.headers["location"] == "/login"


def test_root_opens_public_shop_and_login_has_its_own_route() -> None:
    with TestClient(app) as client:
        home_response = client.get("/", follow_redirects=False)
        login_response = client.get("/login")

    assert home_response.status_code == 303
    assert home_response.headers["location"] == "/shop/all"
    assert login_response.status_code == 200
    assert "登入 Felis AI" in login_response.text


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
