import json
import urllib.error

from fastapi.testclient import TestClient
import pytest

import routes.auth as auth_routes
from lambda_function import app
from models.user import UserModel
from repository.user import user_repository
from services.turnstile import (
    TURNSTILE_ALWAYS_PASS_TEST_SECRET,
    TURNSTILE_VERIFY_URL,
    TurnstileVerificationError,
    turnstile_service,
)


class _FakeResponse:
    def __init__(self, value: object) -> None:
        self._body = json.dumps(value).encode("utf-8")

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


@pytest.fixture
def turnstile_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        auth_routes.environment_handler,
        "TURNSTILE_SECRET_KEY",
        "test-secret",
    )
    monkeypatch.setattr(
        auth_routes.environment_handler,
        "TURNSTILE_SITE_KEY",
        "test-site-key",
    )
    monkeypatch.setattr(
        auth_routes.environment_handler,
        "PUBLIC_BASE_URL",
        "https://shop.example",
    )


def test_turnstile_verifier_posts_secret_and_accepts_matching_response(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
) -> None:
    captured: list[object] = []

    def fake_urlopen(request: object, timeout: int) -> _FakeResponse:
        captured.extend([request, timeout])
        return _FakeResponse(
            {
                "success": True,
                "action": "login",
                "hostname": "shop.example",
            }
        )

    monkeypatch.setattr("services.turnstile.urllib.request.urlopen", fake_urlopen)

    assert turnstile_service.verify_token("captcha-token", "login")
    request = captured[0]
    assert request.full_url == TURNSTILE_VERIFY_URL
    assert request.data == b"secret=test-secret&response=captcha-token"
    assert captured[1] == 5


@pytest.mark.parametrize(
    ("verification", "expected_action"),
    [
        (
            {"success": False, "action": "login", "hostname": "shop.example"},
            "login",
        ),
        (
            {"success": True, "action": "password_reset", "hostname": "shop.example"},
            "login",
        ),
        (
            {"success": True, "action": "login", "hostname": "attacker.example"},
            "login",
        ),
    ],
)
def test_turnstile_verifier_rejects_unsuccessful_or_mismatched_response(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
    verification: dict[str, object],
    expected_action: str,
) -> None:
    monkeypatch.setattr(
        "services.turnstile.urllib.request.urlopen",
        lambda *_args, **_kwargs: _FakeResponse(verification),
    )

    assert not turnstile_service.verify_token("captcha-token", expected_action)


def test_turnstile_verifier_accepts_cloudflare_test_key_response(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
) -> None:
    monkeypatch.setattr(
        auth_routes.environment_handler,
        "TURNSTILE_SECRET_KEY",
        TURNSTILE_ALWAYS_PASS_TEST_SECRET,
    )
    monkeypatch.setattr(
        "services.turnstile.urllib.request.urlopen",
        lambda *_args, **_kwargs: _FakeResponse(
            {"success": True, "hostname": "example.com"}
        ),
    )

    assert turnstile_service.verify_token("XXXX.DUMMY.TOKEN.XXXX", "login")


def test_turnstile_verifier_rejects_missing_token(
    turnstile_config: None,
) -> None:
    assert not turnstile_service.verify_token("", "login")


def test_turnstile_verifier_fails_closed_when_not_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for setting in ("TURNSTILE_SECRET_KEY", "TURNSTILE_SITE_KEY"):
        monkeypatch.setattr(auth_routes.environment_handler, setting, "")
        with pytest.raises(TurnstileVerificationError):
            turnstile_service.verify_token("captcha-token", "login")
        monkeypatch.setattr(
            auth_routes.environment_handler,
            setting,
            "test-secret" if setting == "TURNSTILE_SECRET_KEY" else "test-site-key",
        )


@pytest.mark.parametrize(
    "urlopen_error",
    [
        urllib.error.URLError("offline"),
        TimeoutError("timed out"),
    ],
)
def test_turnstile_verifier_surfaces_provider_errors(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
    urlopen_error: Exception,
) -> None:
    def fail_urlopen(*_args: object, **_kwargs: object) -> _FakeResponse:
        raise urlopen_error

    monkeypatch.setattr("services.turnstile.urllib.request.urlopen", fail_urlopen)

    with pytest.raises(TurnstileVerificationError):
        turnstile_service.verify_token("captcha-token", "login")


def test_auth_pages_render_turnstile_widgets(
    turnstile_config: None,
) -> None:
    with TestClient(app) as client:
        login = client.get("/login")
        forgot_password = client.get("/forgot-password")
        email_verification = client.get("/email-verification")

    assert 'data-sitekey="test-site-key"' in login.text
    assert 'data-action="login"' in login.text
    assert 'data-sitekey="test-site-key"' in forgot_password.text
    assert 'data-action="password_reset"' in forgot_password.text
    assert 'data-sitekey="test-site-key"' in email_verification.text
    assert 'data-action="email_verification"' in email_verification.text
    assert ".auth-card p a" in forgot_password.text
    assert "color: #f8fafc;" in forgot_password.text


def test_auth_pages_disable_submission_when_turnstile_is_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_routes.environment_handler, "TURNSTILE_SITE_KEY", "")
    monkeypatch.setattr(auth_routes.environment_handler, "TURNSTILE_SECRET_KEY", "")

    with TestClient(app) as client:
        login = client.get("/login")
        forgot_password = client.get("/forgot-password")
        email_verification = client.get("/email-verification")

    assert "登入驗證服務目前未設定" in login.text
    assert "驗證服務目前未設定" in forgot_password.text
    assert "驗證服務目前未設定" in email_verification.text
    assert 'class="cf-turnstile"' not in login.text
    assert 'class="cf-turnstile"' not in forgot_password.text
    assert 'class="cf-turnstile"' not in email_verification.text
    assert 'type="submit" class="btn-blue" style="width:100%;" disabled' in login.text
    assert "margin-top:16px;" in forgot_password.text
    assert "disabled>" in forgot_password.text
    assert "disabled>" in email_verification.text


def test_login_rejects_invalid_captcha_before_password_lookup(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
) -> None:
    credential_lookups: list[tuple[str, str]] = []
    monkeypatch.setattr(
        auth_routes.turnstile_service,
        "verify_token",
        lambda _token, _action: False,
    )
    monkeypatch.setattr(
        user_repository,
        "verify_identifier_password",
        lambda identifier, password: credential_lookups.append(
            (identifier, password)
        ),
    )

    with TestClient(app) as client:
        response = client.post(
            "/login",
            data={
                "identifier": "customer",
                "password": "password",
                "cf-turnstile-response": "invalid-token",
            },
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/login?error=captcha"
    assert not credential_lookups


def test_login_rejects_missing_captcha_before_password_lookup(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
) -> None:
    credential_lookups: list[tuple[str, str]] = []
    checked_tokens: list[str] = []

    def reject_token(token: str, _action: str) -> bool:
        checked_tokens.append(token)
        return False

    monkeypatch.setattr(
        auth_routes.turnstile_service,
        "verify_token",
        reject_token,
    )
    monkeypatch.setattr(
        user_repository,
        "verify_identifier_password",
        lambda identifier, password: credential_lookups.append(
            (identifier, password)
        ),
    )

    with TestClient(app) as client:
        response = client.post(
            "/login",
            data={"identifier": "customer", "password": "password"},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/login?error=captcha"
    assert checked_tokens == [""]
    assert not credential_lookups


def test_email_login_rejects_missing_captcha_before_user_lookup(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
) -> None:
    user_lookups: list[str] = []
    monkeypatch.setattr(
        auth_routes.turnstile_service,
        "verify_token",
        lambda _token, _action: False,
    )
    monkeypatch.setattr(
        user_repository,
        "get_by_email",
        lambda email: user_lookups.append(email),
    )

    with TestClient(app) as client:
        response = client.post(
            "/login/email",
            json={
                "email": "customer@example.com",
                "password": "password",
            },
        )

    assert response.status_code == 403
    assert not user_lookups


def test_password_reset_rejects_invalid_captcha_before_account_lookup(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
) -> None:
    account_lookups: list[str] = []
    monkeypatch.setattr(
        auth_routes.turnstile_service,
        "verify_token",
        lambda _token, _action: False,
    )
    monkeypatch.setattr(
        user_repository,
        "get_by_email",
        lambda email: account_lookups.append(email),
    )

    with TestClient(app) as client:
        response = client.post(
            "/forgot-password",
            data={
                "email": "customer@example.com",
                "cf-turnstile-response": "invalid-token",
            },
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/forgot-password?captcha=1"
    assert not account_lookups


def test_email_verification_resend_rejects_invalid_captcha_before_account_lookup(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
) -> None:
    account_lookups: list[str] = []
    monkeypatch.setattr(
        auth_routes.turnstile_service,
        "verify_token",
        lambda _token, action: action == "login",
    )
    monkeypatch.setattr(
        user_repository,
        "get_by_email",
        lambda email: account_lookups.append(email),
    )

    with TestClient(app) as client:
        response = client.post(
            "/email-verification",
            data={
                "email": "customer@example.com",
                "cf-turnstile-response": "invalid-token",
            },
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/email-verification?captcha=1"
    assert not account_lookups


def test_email_verification_resend_checks_captcha_before_lookup(
    monkeypatch: pytest.MonkeyPatch,
    turnstile_config: None,
) -> None:
    user = UserModel(
        user_id="pending-email-user",
        username="customer",
        email="customer@example.com",
        password_hash="test-hash",
        is_email_verified=False,
    )
    checked_actions: list[str] = []
    account_lookups: list[str] = []
    issued: list[UserModel] = []

    def accept_token(_token: str, action: str) -> bool:
        checked_actions.append(action)
        return action == "email_verification"

    monkeypatch.setattr(
        auth_routes.turnstile_service,
        "verify_token",
        accept_token,
    )

    def find_user(email: str) -> UserModel:
        account_lookups.append(email)
        return user

    monkeypatch.setattr(user_repository, "get_by_email", find_user)
    monkeypatch.setattr(
        auth_routes,
        "issue_email_verification",
        lambda target: issued.append(target) or True,
    )

    with TestClient(app) as client:
        response = client.post(
            "/email-verification",
            data={
                "email": user.email,
                "cf-turnstile-response": "valid-token",
            },
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/email-verification?sent=1"
    assert checked_actions == ["email_verification"]
    assert account_lookups == ["customer@example.com"]
    assert issued == [user]
