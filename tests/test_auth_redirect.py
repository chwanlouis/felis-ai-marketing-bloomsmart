from fastapi.testclient import TestClient
import pytest

from lambda_function import app
from models.session import SessionModel
from models.user import UserModel
from repository.product import product_repository
from repository.session import session_repository
from repository.user import user_repository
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


def test_guest_can_browse_and_use_cart_before_login(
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
    assert "加入購物車" in catalog_response.text
    assert "data-guest-cart-add" in catalog_response.text
    assert cart_response.status_code == 200
    assert "data-guest-checkout" in cart_response.text
    assert "guest-cart.js" in cart_response.text


def test_login_merges_guest_cart_with_existing_session_cart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _customer_user()
    session = SessionModel(
        session_id="test-session",
        user_id=user.user_id,
        username=user.username,
        role=user.role,
        created_at=1,
        expires_at=9999999999,
        cart=[{"product_id": "public-product", "quantity": "2"}],
    )
    saved_cart: list[dict[str, object]] = []
    monkeypatch.setattr(
        user_repository,
        "verify_identifier_password",
        lambda _identifier, _password: user,
    )
    monkeypatch.setattr(session_repository, "create_session", lambda user: session)

    def save_cart(_session_id: str, cart: list[dict[str, object]]) -> bool:
        saved_cart.extend(cart)
        return True

    monkeypatch.setattr(session_repository, "update_cart", save_cart)
    monkeypatch.setattr(
        product_repository,
        "get_product",
        lambda _product_id: {"unit": "件", "is_suspend": False},
    )

    with TestClient(app) as client:
        response = client.post(
            "/login",
            data={
                "identifier": user.username,
                "password": "test-password",
                "guest_cart": '{"public-product": 3, "another-product": 1}',
            },
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/shop/cart?guest_cart_merged=1"
    assert saved_cart == [
        {"product_id": "public-product", "quantity": 5},
        {"product_id": "another-product", "quantity": 1},
    ]


def test_root_opens_public_shop_and_login_has_its_own_route() -> None:
    with TestClient(app) as client:
        home_response = client.get("/", follow_redirects=False)
        login_response = client.get("/login")

    assert home_response.status_code == 303
    assert home_response.headers["location"] == "/shop/all"
    assert login_response.status_code == 200
    assert "登入 Felis AI" in login_response.text


def test_successful_registration_shows_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(user_repository, "create_user", lambda **_kwargs: _customer_user())

    with TestClient(app) as client:
        registration_response = client.post(
            "/register",
            data={
                "username": "new-customer",
                "email": "new-customer@example.com",
                "password": "valid-password",
                "phone_number": "61234567",
            },
            follow_redirects=False,
        )
        login_response = client.get(registration_response.headers["location"])

    assert registration_response.status_code == 303
    assert registration_response.headers["location"] == "/login?registered=1"
    assert "success-msg" in login_response.text
    assert "註冊成功" in login_response.text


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
