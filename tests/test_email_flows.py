from decimal import Decimal
from email import policy
from email.parser import BytesParser

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

import routes.auth as auth_routes
import routes.shop as shop_routes
from lambda_function import app
from models.order import OrderModel
from models.session import SessionModel
from models.user import UserModel
from repository.order import order_repository
from repository.session import session_repository
from repository.user import user_repository, verify_password
from services import email as email_service
from services.invoice_pdf import build_invoice_pdf
from tools.permissions import get_current_user


def test_password_reset_email_and_single_use_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = UserModel(
        user_id="reset-user",
        username="customer",
        email="customer@example.com",
        password_hash="old-hash",
        is_email_verified=True,
        is_validated=True,
    )
    stored_tokens: list[tuple[str, int, int]] = []
    sent_emails: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(auth_routes.environment_handler, "PUBLIC_BASE_URL", "https://shop.example")
    monkeypatch.setattr(user_repository, "get_by_email", lambda _email: user)
    def store_reset_token(
        user_id: str,
        token_hash: str,
        expires_at: int,
        requested_at: int,
    ) -> bool:
        user.password_reset_token_hash = token_hash
        user.password_reset_expires_at = expires_at
        stored_tokens.append((user_id, token_hash, expires_at))
        return True

    monkeypatch.setattr(user_repository, "store_password_reset_token", store_reset_token)
    monkeypatch.setattr(
        auth_routes,
        "send_email",
        lambda *args, **kwargs: sent_emails.append((args, kwargs)),
    )

    with TestClient(app) as client:
        request_response = client.post(
            "/forgot-password",
            data={"email": user.email},
            follow_redirects=False,
        )
        forgot_page = client.get(request_response.headers["location"])

    assert request_response.headers["location"] == "/forgot-password?sent=1"
    assert "如該電郵地址符合資格" in forgot_page.text
    assert len(stored_tokens) == 1
    assert len(sent_emails) == 1
    token = sent_emails[0][0][2].split("/reset-password?token=")[1].splitlines()[0]
    assert token.startswith(f"{user.user_id}.")
    assert token not in stored_tokens[0][1]
    assert stored_tokens[0][2] > auth_routes.time.time()

    monkeypatch.setattr(user_repository, "get_user_by_id", lambda _user_id: user)
    consumed: list[tuple[str, str, int, str]] = []

    def consume_token(user_id: str, token_hash: str, now: int, password_hash: str) -> bool:
        consumed.append((user_id, token_hash, now, password_hash))
        return True

    monkeypatch.setattr(user_repository, "consume_password_reset_token", consume_token)
    with TestClient(app) as client:
        reset_page = client.get(f"/reset-password?token={token}")
        reset_response = client.post(
            "/reset-password",
            data={
                "token": token,
                "password": "a-new-password",
                "confirm_password": "a-new-password",
            },
            follow_redirects=False,
        )

    assert reset_page.status_code == 200
    assert "設定新密碼" in reset_page.text
    assert reset_response.headers["location"] == "/login?password_reset=1"
    assert len(consumed) == 1
    assert verify_password("a-new-password", consumed[0][3])


def test_registration_sends_email_verification_to_pending_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = UserModel(
        user_id="new-user",
        username="new-customer",
        email="new-customer@example.com",
        password_hash="test-hash",
        is_validated=False,
    )
    stored: list[tuple[str, str, int, int]] = []
    sent: list[tuple] = []
    monkeypatch.setattr(auth_routes.environment_handler, "PUBLIC_BASE_URL", "https://shop.example")
    monkeypatch.setattr(user_repository, "create_user", lambda **_kwargs: user)
    monkeypatch.setattr(
        user_repository,
        "store_email_verification_token",
        lambda *args: stored.append(args) or True,
    )
    monkeypatch.setattr(
        auth_routes,
        "send_email",
        lambda *args, **_kwargs: sent.append(args),
    )

    with TestClient(app) as client:
        response = client.post(
            "/register",
            data={
                "username": user.username,
                "email": user.email,
                "password": "valid-password",
                "phone_number": "61234567",
            },
            follow_redirects=False,
        )

    assert response.headers["location"] == "/login?registered=1"
    assert len(stored) == 1
    assert len(sent) == 1
    assert "https://shop.example/verify-email/" in sent[0][2]


def test_email_verification_requires_post_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "verify-user.secret-value"
    token_hash = auth_routes._token_hash(token)
    user = UserModel(
        user_id="verify-user",
        username="customer",
        email="customer@example.com",
        password_hash="test-hash",
        is_email_verified=False,
        email_verification_token_hash=token_hash,
        email_verification_expires_at=4_000_000_000,
    )
    consumed: list[tuple[str, str, int]] = []
    monkeypatch.setattr(user_repository, "get_user_by_id", lambda _user_id: user)

    def consume_token(user_id: str, stored_hash: str, now: int) -> bool:
        consumed.append((user_id, stored_hash, now))
        return True

    monkeypatch.setattr(user_repository, "consume_email_verification_token", consume_token)
    with TestClient(app) as client:
        page = client.get(f"/verify-email/{token}")
        response = client.post(
            "/verify-email",
            data={"token": token},
            follow_redirects=False,
        )

    assert page.status_code == 200
    assert "確認並驗證" in page.text
    assert response.headers["location"] == "/login?email_verified=1"
    assert len(consumed) == 1
    assert consumed[0][1] == token_hash


def test_password_reset_mismatch_renders_html_without_consuming_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "reset-user.secret-value"
    user = UserModel(
        user_id="reset-user",
        username="customer",
        email="customer@example.com",
        password_hash="old-hash",
        is_email_verified=True,
        password_reset_token_hash=auth_routes._token_hash(token),
        password_reset_expires_at=4_000_000_000,
    )
    consumed: list[str] = []
    monkeypatch.setattr(user_repository, "get_user_by_id", lambda _user_id: user)
    monkeypatch.setattr(
        user_repository,
        "consume_password_reset_token",
        lambda *_args: consumed.append("used") or True,
    )

    with TestClient(app) as client:
        response = client.post(
            "/reset-password",
            data={
                "token": token,
                "password": "first-password",
                "confirm_password": "different-password",
            },
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "兩次輸入的密碼不一致" in response.text
    assert not consumed


def test_order_confirmation_sends_pdf_to_verified_customer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = UserModel(
        user_id="admin",
        username="admin",
        password_hash="test-hash",
        role="admin",
    )
    customer = UserModel(
        user_id="customer",
        username="verified-customer",
        email="customer@example.com",
        password_hash="test-hash",
        is_email_verified=True,
    )
    order = OrderModel(
        order_id="order-12345678",
        user_id=customer.user_id,
        username=customer.username,
        items=[
            {
                "name": "Product",
                "quantity": 2,
                "actual_weight": Decimal("2"),
                "weight_unit": "kg",
                "unit_price": Decimal("5"),
                "line_total": Decimal("10"),
            }
        ],
        total=Decimal("10"),
        created_at=1,
    )
    status_updates: list[str] = []
    email_updates: list[tuple[str, int]] = []
    sent: list[tuple[tuple, dict]] = []
    admin_session = SessionModel(
        session_id="admin-session",
        user_id=admin.user_id,
        username=admin.username,
        role=admin.role,
        created_at=1,
        expires_at=4_000_000_000,
    )
    monkeypatch.setattr(
        session_repository,
        "get_valid_session",
        lambda _session_id: admin_session,
    )
    monkeypatch.setattr(order_repository, "get_by_id", lambda _order_id: order)

    def update_status(_order_id: str, new_status: str) -> bool:
        order.status = new_status
        status_updates.append(new_status)
        return True

    monkeypatch.setattr(order_repository, "update_status", update_status)
    monkeypatch.setattr(
        order_repository,
        "update_invoice_email_status",
        lambda _order_id, status, sent_at=0: (
            email_updates.append((status, sent_at))
            or True
        ),
    )
    monkeypatch.setattr(
        user_repository,
        "get_user_by_id",
        lambda user_id: customer if user_id == customer.user_id else admin,
    )
    monkeypatch.setattr(shop_routes, "build_invoice_pdf", lambda _order, _customer: b"%PDF-test")
    monkeypatch.setattr(
        shop_routes,
        "send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)),
    )
    with TestClient(app, cookies={"session": admin_session.session_id}) as client:
        response = client.post(
            f"/orders/{order.order_id}/status",
            data={"status": "confirmed"},
            follow_redirects=False,
        )

    assert response.headers["location"] == "/orders?invoice=sent"
    assert status_updates == ["confirmed"]
    assert [status for status, _sent_at in email_updates] == ["sending", "sent"]
    assert len(sent) == 1
    assert sent[0][0][0] == customer.email
    assert sent[0][1]["attachment"] == b"%PDF-test"
    assert sent[0][1]["attachment_filename"] == "invoice-order-12.pdf"


def test_email_service_sends_pdf_as_mime_attachment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict] = []
    monkeypatch.setattr(email_service.environment_handler, "EMAIL_FROM_ADDRESS", "sender@example.com")
    monkeypatch.setattr(
        email_service.ses_client,
        "send_email",
        lambda **kwargs: captured.append(kwargs),
    )

    email_service.send_email(
        "customer@example.com",
        "Invoice",
        "Attached is your invoice.",
        "<p>Attached is your invoice.</p>",
        attachment=b"%PDF-test",
        attachment_filename="invoice.pdf",
    )

    message = BytesParser(policy=policy.default).parsebytes(
        captured[0]["Content"]["Raw"]["Data"]
    )
    attachment = next(message.iter_attachments())
    assert captured[0]["Destination"]["ToAddresses"] == ["customer@example.com"]
    assert message["Subject"] == "Invoice"
    assert attachment.get_filename() == "invoice.pdf"
    assert attachment.get_content() == b"%PDF-test"


def test_invoice_is_skipped_for_unverified_customer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = UserModel(
        user_id="customer",
        username="customer",
        email="customer@example.com",
        password_hash="test-hash",
        is_email_verified=False,
    )
    order = OrderModel(
        order_id="order-unverified",
        user_id=customer.user_id,
        username=customer.username,
        status="confirmed",
        created_at=1,
    )
    recorded_statuses: list[str] = []
    sent: list[tuple] = []
    monkeypatch.setattr(order_repository, "get_by_id", lambda _order_id: order)
    monkeypatch.setattr(user_repository, "get_user_by_id", lambda _user_id: customer)
    monkeypatch.setattr(
        order_repository,
        "update_invoice_email_status",
        lambda _order_id, status, sent_at=0: recorded_statuses.append(status) or True,
    )
    monkeypatch.setattr(
        shop_routes,
        "send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)),
    )

    result = shop_routes._send_invoice(order.order_id)

    assert result == "skipped"
    assert recorded_statuses == ["skipped"]
    assert not sent


def test_password_reset_does_not_send_to_unverified_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = UserModel(
        user_id="unverified",
        username="customer",
        email="customer@example.com",
        password_hash="test-hash",
        is_email_verified=False,
    )
    issued: list[UserModel] = []
    monkeypatch.setattr(user_repository, "get_by_email", lambda _email: user)
    monkeypatch.setattr(
        auth_routes,
        "_issue_password_reset_email",
        lambda target: issued.append(target) or True,
    )

    with TestClient(app) as client:
        response = client.post(
            "/forgot-password",
            data={"email": user.email},
            follow_redirects=False,
        )

    assert response.headers["location"] == "/forgot-password?sent=1"
    assert not issued


def test_invoice_pdf_contains_pdf_signature() -> None:
    order = OrderModel(
        order_id="invoice-test",
        user_id="customer",
        username="customer",
        items=[{"name": "Product", "quantity": 1, "unit_price": "10", "line_total": "10"}],
        total=Decimal("10"),
        created_at=1,
    )
    customer = UserModel(
        user_id="customer",
        username="customer",
        email="customer@example.com",
        password_hash="test-hash",
    )

    pdf = build_invoice_pdf(order, customer)

    assert pdf.startswith(b"%PDF-")


def test_password_reset_auth_version_revokes_existing_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = UserModel(
        user_id="reset-user",
        username="customer",
        password_hash="new-hash",
        auth_version=2,
    )
    old_session = SessionModel(
        session_id="old-session",
        user_id=user.user_id,
        username=user.username,
        role=user.role,
        created_at=1,
        expires_at=4_000_000_000,
        auth_version=1,
    )
    deleted: list[str] = []
    monkeypatch.setattr(user_repository, "get_user_by_id", lambda _user_id: user)
    monkeypatch.setattr(
        session_repository,
        "delete_session",
        lambda session_id: deleted.append(session_id) or True,
    )

    with pytest.raises(HTTPException) as raised:
        get_current_user(old_session)

    assert raised.value.status_code == 401
    assert deleted == [old_session.session_id]
