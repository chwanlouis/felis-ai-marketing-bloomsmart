from fastapi.testclient import TestClient
import pytest

import routes.auth as auth_routes
import routes.customers as customers_routes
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
    monkeypatch.setattr(
        auth_routes.turnstile_service,
        "verify_token",
        lambda _token, _action: True,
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
                "cf-turnstile-response": "test-token",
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


def test_admin_can_manage_customer_validation_suspension_and_phone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = UserModel(
        user_id="admin-1",
        username="admin",
        password_hash="test-hash",
        role="admin",
    )
    customer = UserModel(
        user_id="customer-2",
        username="pending-customer",
        phone_number="+85261234567",
        is_validated=False,
    )
    monkeypatch.setattr(user_repository, "list_users", lambda: [customer])
    monkeypatch.setattr(
        user_repository,
        "get_user_by_id",
        lambda user_id: customer if user_id == customer.user_id else None,
    )
    monkeypatch.setattr(
        user_repository,
        "update_validation_status",
        lambda _user_id, value: setattr(customer, "is_validated", value) or True,
    )
    monkeypatch.setattr(
        user_repository,
        "update_active_status",
        lambda _user_id, value: setattr(customer, "is_active", value) or True,
    )

    def update_phone(_user_id: str, phone_number: str) -> str:
        customer.phone_number = f"+852{phone_number}"
        customer.is_validated = False
        return "updated_revalidate"

    monkeypatch.setattr(user_repository, "update_phone_number", update_phone)
    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        with TestClient(app) as client:
            page = client.get("/customers")
            validated = client.post("/customers/customer-2/validate", follow_redirects=False)
            suspended = client.post("/customers/customer-2/suspend", follow_redirects=False)
            activated = client.post("/customers/customer-2/activate", follow_redirects=False)
            phone_updated = client.post(
                "/customers/customer-2/phone",
                data={"phone_number": "69876543"},
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert "待管理員驗證" in page.text
    assert validated.headers["location"] == "/customers?notice=validated"
    assert suspended.headers["location"] == "/customers?notice=suspended"
    assert activated.headers["location"] == "/customers?notice=activated"
    assert phone_updated.headers["location"] == "/customers?notice=phone_updated_revalidate"
    assert customer.phone_number == "+85269876543"
    assert not customer.is_validated


def test_api_authentication_failure_remains_401() -> None:
    with TestClient(app) as client:
        response = client.get("/products", headers={"accept": "application/json"})

    assert response.status_code == 401


def test_admin_contact_form_updates_email_and_phone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = UserModel(
        user_id="admin-user",
        username="admin",
        password_hash="admin-hash",
        role="admin",
    )
    customer = UserModel(
        user_id="customer-3",
        username="customer",
        email="old@example.com",
        phone_number="+85261234567",
        password_hash="customer-hash",
        is_email_verified=True,
    )
    updated_fields: list[tuple[str, str, str]] = []
    verification_emails: list[str] = []

    def update_contact(user_id: str, email: str, phone_number: str) -> str:
        updated_fields.append((user_id, email, phone_number))
        customer.email = email.lower()
        customer.phone_number = f"+852{phone_number}"
        customer.is_email_verified = False
        customer.is_validated = False
        return "updated_revalidate"

    monkeypatch.setattr(
        user_repository,
        "get_user_by_id",
        lambda user_id: customer if user_id == customer.user_id else None,
    )
    monkeypatch.setattr(user_repository, "update_customer_contact", update_contact)
    monkeypatch.setattr(
        customers_routes,
        "issue_email_verification",
        lambda user: verification_emails.append(user.email or "") or True,
    )
    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/customers/{customer.user_id}/contact",
                data={
                    "email": "new@example.com",
                    "phone_number": "69876543",
                },
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.headers["location"] == (
        "/customers?notice=email_verification_sent_revalidate"
    )
    assert updated_fields == [(customer.user_id, "new@example.com", "69876543")]
    assert verification_emails == ["new@example.com"]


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
