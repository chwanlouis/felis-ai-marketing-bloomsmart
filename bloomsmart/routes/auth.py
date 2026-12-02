import hashlib
import hmac
import secrets
import time
from html import escape
from urllib.parse import urlencode, urlsplit
from enum import StrEnum
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Cookie, Form, HTTPException, Query, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from repository.session import DEFAULT_SESSION_EXPIRE_SECONDS, session_repository
from repository.user import hash_password, user_repository
from tools.webpage import (
    get_email_verification_confirm_html,
    get_email_verification_html,
    get_forgot_password_html,
    get_login_html,
    get_registration_html,
    get_reset_password_html,
)
from models.auth import EmailLoginRequest, SetPasswordRequest
from models.user import UserModel
from tools.logger import get_logger
from tools.roles import AuthenticatedUser
from services.cart_service import merge_guest_cart
from services.brevo import EmailDeliveryError, email_service
from services.turnstile import TurnstileVerificationError, turnstile_service
from tools.env_handler import environment_handler


router = APIRouter()
logger = get_logger(__name__)
PASSWORD_RESET_TTL_SECONDS = 30 * 60
EMAIL_VERIFICATION_TTL_SECONDS = 24 * 60 * 60


def _landing_url() -> str:
    return "/shop/all"


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _new_token(user_id: str) -> str:
    return f"{user_id}.{secrets.token_urlsafe(32)}"


def _token_user_id(token: str) -> str | None:
    user_id, separator, secret = token.partition(".")
    if not separator or not user_id or not secret:
        return None
    return user_id


def _base_url() -> str:
    configured = environment_handler.PUBLIC_BASE_URL.strip().rstrip("/")
    parsed = urlsplit(configured)
    is_https_origin = parsed.scheme == "https" and bool(parsed.netloc)
    is_local_http_origin = (
        parsed.scheme == "http"
        and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    )
    if (
        not (is_https_origin or is_local_http_origin)
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or (
            parsed.port is not None
            and not 1 <= parsed.port <= 65535
        )
    ):
        raise RuntimeError("PUBLIC_BASE_URL must be a canonical HTTPS origin")
    return configured


def _create_password_reset_link(
    user: UserModel,
    *,
    admin_issued: bool = False,
) -> tuple[str, str] | None:
    if (
        not user.is_active
        or not user.is_validated
        or (not admin_issued and (not user.email or not user.is_email_verified))
    ):
        return None
    token = _new_token(user.user_id)
    token_hash = _token_hash(token)
    now = int(time.time())
    stored = False
    try:
        store_token = (
            user_repository.store_admin_password_reset_token
            if admin_issued
            else user_repository.store_password_reset_token
        )
        if not store_token(user.user_id, token_hash, now + PASSWORD_RESET_TTL_SECONDS, now):
            return None
        stored = True
        return f"{_base_url()}/reset-password?token={token}", token_hash
    except (RuntimeError, ValueError):
        logger.exception("Password reset URL could not be issued: user_id=%s", user.user_id)
        if stored:
            try:
                user_repository.clear_password_reset_token(user.user_id, token_hash)
            except RuntimeError:
                logger.exception("Password reset token cleanup failed: user_id=%s", user.user_id)
        return None


def create_password_reset_url(
    user: UserModel,
    *,
    admin_issued: bool = False,
) -> str | None:
    issued = _create_password_reset_link(user, admin_issued=admin_issued)
    return issued[0] if issued else None


def _issue_password_reset_email(user: UserModel) -> bool:
    if not user.email or not user.is_email_verified:
        return False
    issued = _create_password_reset_link(user)
    if not issued:
        return False
    link, token_hash = issued
    try:
        email_service.send_email(
            user.email,
            "重設 Bloomsmart 密碼",
            f"請使用以下連結重設密碼（30 分鐘內有效）：\n{link}\n\n"
            "如果你沒有要求重設密碼，請忽略此電郵。",
            (
                "<p>請按以下連結重設密碼（30 分鐘內有效）：</p>"
                f'<p><a href="{escape(link, quote=True)}">重設密碼</a></p>'
                "<p>如果你沒有要求重設密碼，請忽略此電郵。</p>"
            ),
        )
        return True
    except (EmailDeliveryError, RuntimeError, ValueError):
        logger.exception("Password reset email could not be issued: user_id=%s", user.user_id)
        try:
            user_repository.clear_password_reset_token(user.user_id, token_hash)
        except RuntimeError:
            logger.exception("Password reset token cleanup failed: user_id=%s", user.user_id)
        return False


def issue_email_verification(user: UserModel) -> bool:
    if not user.email or user.is_email_verified:
        return False
    token = _new_token(user.user_id)
    token_hash = _token_hash(token)
    now = int(time.time())
    try:
        if not user_repository.store_email_verification_token(
            user.user_id,
            token_hash,
            now + EMAIL_VERIFICATION_TTL_SECONDS,
            now,
        ):
            return False
        link = f"{_base_url()}/verify-email/{token}"
        email_service.send_email(
            user.email,
            "驗證 Bloomsmart 電郵地址",
            f"請在 24 小時內開啟以下連結並確認電郵地址：\n{link}",
            (
                "<p>請在 24 小時內開啟以下連結並確認電郵地址：</p>"
                f'<p><a href="{escape(link, quote=True)}">驗證電郵地址</a></p>'
            ),
        )
        return True
    except (EmailDeliveryError, RuntimeError, ValueError):
        logger.exception("Email verification could not be issued: user_id=%s", user.user_id)
        try:
            user_repository.clear_email_verification_token(user.user_id, token_hash)
        except RuntimeError:
            logger.exception("Email verification token cleanup failed: user_id=%s", user.user_id)
        return False


def _valid_password_reset_user(token: str) -> tuple[UserModel, str] | None:
    user_id = _token_user_id(token)
    if not user_id:
        return None
    user = user_repository.get_user_by_id(user_id)
    token_hash = _token_hash(token)
    if (
        not user
        or (not user.is_email_verified and not user.password_reset_admin_issued)
        or not user.is_active
        or not user.is_validated
        or not user.password_reset_token_hash
        or not user.password_reset_expires_at
        or user.password_reset_expires_at <= int(time.time())
        or not hmac.compare_digest(user.password_reset_token_hash, token_hash)
    ):
        return None
    return user, token_hash


def _valid_email_verification_user(token: str) -> tuple[UserModel, str] | None:
    user_id = _token_user_id(token)
    if not user_id:
        return None
    user = user_repository.get_user_by_id(user_id)
    token_hash = _token_hash(token)
    if (
        not user
        or not user.email
        or user.is_email_verified
        or not user.email_verification_token_hash
        or not user.email_verification_expires_at
        or user.email_verification_expires_at <= int(time.time())
        or not hmac.compare_digest(user.email_verification_token_hash, token_hash)
    ):
        return None
    return user, token_hash


def _session_response(
    user: UserModel,
    guest_cart: str = "",
) -> RedirectResponse:
    session = session_repository.create_session(user=user)
    if not session:
        logger.error("Login session creation failed: user_id=%s", user.user_id)
        return RedirectResponse(url="/login?error=session", status_code=status.HTTP_303_SEE_OTHER)

    if guest_cart:
        try:
            cart_saved = merge_guest_cart(session, guest_cart)
        except ValueError as exc:
            logger.warning("Guest cart could not be merged: user_id=%s error=%s", user.user_id, exc)
            session_repository.delete_session(session.session_id)
            return RedirectResponse(url="/login?error=cart", status_code=status.HTTP_303_SEE_OTHER)
        if not cart_saved:
            logger.error("Guest cart persistence failed: user_id=%s", user.user_id)
            session_repository.delete_session(session.session_id)
            return RedirectResponse(url="/login?error=cart", status_code=status.HTTP_303_SEE_OTHER)
        landing_url = "/shop/cart?guest_cart_merged=1"
    else:
        landing_url = _landing_url()

    response = RedirectResponse(url=landing_url, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        key="session",
        value=session.session_id,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=DEFAULT_SESSION_EXPIRE_SECONDS,
    )
    logger.info("Login session cookie issued: user_id=%s", user.user_id)
    return response


@router.get("/", response_class=HTMLResponse)
def public_home() -> RedirectResponse:
    return RedirectResponse(url="/shop/all", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/login", response_class=HTMLResponse)
def login_page(
    error: str = Query(default=""),
    registered: str = Query(default=""),
    email_verified: str = Query(default=""),
    password_reset: str = Query(default=""),
    session: str = Cookie(default=None),
):
    if session:
        active_session = session_repository.get_valid_session(session)
        if active_session:
            user = user_repository.get_user_by_id(active_session.user_id)
            if (
                user
                and user.is_active
                and user.is_validated
                and user.auth_version == active_session.auth_version
            ):
                return RedirectResponse(
                    url=_landing_url(),
                    status_code=status.HTTP_303_SEE_OTHER,
                )
            session_repository.delete_session(active_session.session_id)
    messages = {
        "1": "帳號、電郵地址、手機號碼或密碼錯誤，請重新再試。",
        "session": "無法建立登入工作階段，請稍後再試。",
        "cart": "購物車無法同步，請保留購物車資料並重新登入。",
        "captcha": "請完成驗證後再登入。",
        "captcha_unavailable": "驗證服務暫時無法使用，請稍後再試。",
    }
    turnstile_enabled = bool(
        environment_handler.TURNSTILE_SITE_KEY.strip()
        and environment_handler.TURNSTILE_SECRET_KEY.strip()
    )
    error_message = messages.get(error, "")
    if not turnstile_enabled:
        error_message = "登入驗證服務目前未設定，請稍後再試。"
    success_message = ""
    if not error:
        if email_verified == "1":
            success_message = "電郵地址已驗證。帳戶仍需經管理員驗證後才可登入。"
        elif password_reset == "1":
            success_message = "密碼已更新，請使用新密碼登入。"
        elif registered == "1":
            success_message = (
                "註冊成功。如已提供電郵，請開啟驗證連結；帳戶需經管理員驗證後才可登入。"
            )
    return get_login_html(
        error_msg=error_message,
        success_msg=success_message,
        turnstile_site_key=environment_handler.TURNSTILE_SITE_KEY,
        turnstile_enabled=turnstile_enabled,
    )


@router.post("/login")
def handle_login(
    identifier: str = Form(...),
    password: str = Form(...),
    captcha_token: str | None = Form(
        default=None,
        alias="cf-turnstile-response",
        max_length=2048,
    ),
    guest_cart: str = Form(default=""),
) -> RedirectResponse:
    try:
        captcha_valid = turnstile_service.verify_token(captcha_token or "", "login")
    except TurnstileVerificationError as exc:
        logger.error("Turnstile login verification unavailable: %s", exc)
        return RedirectResponse(
            url="/login?error=captcha_unavailable",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if not captcha_valid:
        return RedirectResponse(
            url="/login?error=captcha",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    user = user_repository.verify_identifier_password(identifier, password)
    if not user:
        logger.warning("Password login failed")
        return RedirectResponse(url="/login?error=1", status_code=status.HTTP_303_SEE_OTHER)

    logger.info("Password login succeeded: user_id=%s", user.user_id)
    return _session_response(user, guest_cart)


@router.post("/login/email")
def handle_email_login(payload: EmailLoginRequest) -> RedirectResponse:
    try:
        captcha_valid = turnstile_service.verify_token(
            payload.captcha_token,
            "login",
        )
    except TurnstileVerificationError as exc:
        logger.error("Turnstile email login verification unavailable: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is temporarily unavailable",
        ) from exc
    if not captcha_valid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CAPTCHA verification failed",
        )

    user = user_repository.get_by_email(payload.email)
    if not user or not user.is_active or not user.is_validated:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    stored_hash = user.password_hash
    if not stored_hash or not user_repository.verify_credentials(user.username, payload.password):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return _session_response(user)


@router.post("/set-password")
def handle_set_password(
    payload: SetPasswordRequest,
    current_user: AuthenticatedUser,
):
    if current_user.user_id != payload.user_id:
        raise HTTPException(status_code=401, detail="Authenticated session required")
    if not user_repository.update_password(payload.user_id, payload.password):
        raise HTTPException(status_code=500, detail="Unable to set password")
    return {"ok": True}


class RegisterError(StrEnum):
    INVALID_OR_DUPLICATE = "1"
    SYSTEM_ERROR = "2"


ERROR_MESSAGES: dict[RegisterError, str] = {
    RegisterError.INVALID_OR_DUPLICATE: "手機號碼格式不正確，或此手機號碼已經註冊。",
    RegisterError.SYSTEM_ERROR: "系統暫時無法完成註冊，請稍後再試。",
}


def _redirect(path: str, **params: str) -> RedirectResponse:
    clean_params = {k: v for k, v in params.items() if v}
    url = f"{path}?{urlencode(clean_params)}" if clean_params else path
    return RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)


@router.get("/register", response_class=HTMLResponse)
def registration_page(
    error: str = Query(default=""),
    detail: str = Query(default=""),
):
    try:
        err_enum = RegisterError(error)
        message = ERROR_MESSAGES[err_enum]
        if detail:
            message = f"{message} 詳細：{detail}"
    except ValueError:
        message = ""

    return get_registration_html(error_msg=message)


@router.get("/forgot-password", response_class=HTMLResponse)
def forgot_password_page(
    sent: str = Query(default=""),
    expired: str = Query(default=""),
    error: str = Query(default=""),
    captcha: str = Query(default=""),
) -> str:
    message = ""
    is_error = False
    turnstile_enabled = bool(
        environment_handler.TURNSTILE_SITE_KEY.strip()
        and environment_handler.TURNSTILE_SECRET_KEY.strip()
    )
    if not turnstile_enabled:
        message = "驗證服務目前未設定，請稍後再試。"
        is_error = True
    elif captcha == "1":
        message = "驗證未通過，請完成驗證後重試。"
        is_error = True
    elif sent == "1":
        message = "如該電郵地址符合資格，我們會發送密碼重設連結。"
    elif expired == "1":
        message = "重設連結無效或已過期，請重新申請。"
        is_error = True
    elif error == "1":
        message = "目前無法處理要求，請稍後再試。"
        is_error = True
    return get_forgot_password_html(
        message,
        is_error=is_error,
        turnstile_site_key=environment_handler.TURNSTILE_SITE_KEY,
        turnstile_enabled=turnstile_enabled,
    )


@router.post("/forgot-password")
def request_password_reset(
    email: str = Form(...),
    captcha_token: str | None = Form(
        default=None,
        alias="cf-turnstile-response",
        max_length=2048,
    ),
) -> RedirectResponse:
    try:
        captcha_valid = turnstile_service.verify_token(
            captcha_token or "",
            "password_reset",
        )
    except TurnstileVerificationError as exc:
        logger.error("Turnstile password reset verification unavailable: %s", exc)
        return _redirect("/forgot-password", error="1")
    if not captcha_valid:
        return _redirect("/forgot-password", captcha="1")

    user = user_repository.get_by_email(email)
    if (
        user
        and user.email
        and user.is_email_verified
        and user.is_active
        and user.is_validated
    ):
        _issue_password_reset_email(user)
    return _redirect("/forgot-password", sent="1")


@router.get("/reset-password", response_class=HTMLResponse)
def reset_password_page(token: str = Query(default="")) -> Response:
    if not _valid_password_reset_user(token):
        return _redirect("/forgot-password", expired="1")
    return get_reset_password_html(token)


@router.post("/reset-password", response_class=HTMLResponse)
def reset_password(
    token: str = Form(...),
    password: str = Form(..., min_length=8),
    confirm_password: str = Form(..., min_length=8),
) -> Response:
    valid_token = _valid_password_reset_user(token)
    if not valid_token:
        return _redirect("/forgot-password", expired="1")
    if password != confirm_password:
        return get_reset_password_html(
            token,
            message="兩次輸入的密碼不一致。",
            is_error=True,
        )
    user, token_hash = valid_token
    try:
        updated = user_repository.consume_password_reset_token(
            user.user_id,
            token_hash,
            int(time.time()),
            hash_password(password),
        )
    except RuntimeError:
        logger.exception("Password reset failed: user_id=%s", user.user_id)
        return _redirect("/forgot-password", error="1")
    if not updated:
        return _redirect("/forgot-password", expired="1")
    return _redirect("/login", password_reset="1")


@router.get("/email-verification", response_class=HTMLResponse)
def email_verification_page(
    sent: str = Query(default=""),
    invalid: str = Query(default=""),
    error: str = Query(default=""),
    captcha: str = Query(default=""),
) -> str:
    message = ""
    is_error = False
    turnstile_enabled = bool(
        environment_handler.TURNSTILE_SITE_KEY.strip()
        and environment_handler.TURNSTILE_SECRET_KEY.strip()
    )
    if not turnstile_enabled:
        message = "驗證服務目前未設定，請稍後再試。"
        is_error = True
    elif captcha == "1":
        message = "請完成驗證後再發送電郵驗證連結。"
        is_error = True
    elif error == "1":
        message = "驗證服務暫時無法使用，請稍後再試。"
        is_error = True
    elif sent == "1":
        message = "如該電郵地址需要驗證，我們會發送驗證連結。"
    elif invalid == "1":
        message = "驗證連結無效、已過期或已使用。"
        is_error = True
    return get_email_verification_html(
        message,
        is_error=is_error,
        turnstile_site_key=environment_handler.TURNSTILE_SITE_KEY,
        turnstile_enabled=turnstile_enabled,
    )


@router.post("/email-verification")
def resend_email_verification(
    email: str = Form(...),
    captcha_token: str | None = Form(
        default=None,
        alias="cf-turnstile-response",
        max_length=2048,
    ),
) -> RedirectResponse:
    try:
        captcha_valid = turnstile_service.verify_token(
            captcha_token or "",
            "email_verification",
        )
    except TurnstileVerificationError as exc:
        logger.error("Turnstile email verification unavailable: %s", exc)
        return _redirect("/email-verification", error="1")
    if not captcha_valid:
        return _redirect("/email-verification", captcha="1")

    user = user_repository.get_by_email(email)
    if user:
        issue_email_verification(user)
    return _redirect("/email-verification", sent="1")


@router.get("/verify-email/{token}", response_class=HTMLResponse)
def confirm_email_verification_page(token: str) -> Response:
    if not _valid_email_verification_user(token):
        return _redirect("/email-verification", invalid="1")
    return get_email_verification_confirm_html(token)


@router.post("/verify-email")
def confirm_email_verification(token: str = Form(...)) -> RedirectResponse:
    valid_token = _valid_email_verification_user(token)
    if not valid_token:
        return _redirect("/email-verification", invalid="1")
    user, token_hash = valid_token
    try:
        verified = user_repository.consume_email_verification_token(
            user.user_id,
            token_hash,
            int(time.time()),
        )
    except RuntimeError:
        logger.exception("Email verification failed: user_id=%s", user.user_id)
        return _redirect("/email-verification", invalid="1")
    if not verified:
        return _redirect("/email-verification", invalid="1")
    return _redirect("/login", email_verified="1")


@router.post("/register")
def register_user(
    username: str = Form(...),
    email: str = Form(default=""),
    password: str = Form(...),
    phone_number: str = Form(...),
) -> RedirectResponse:
    try:
        user = user_repository.create_user(
            username=username,
            email=email,
            phone_number=phone_number,
            password=password,
        )
    except ValidationError as exc:
        logger.exception("Registration validation failed for username=%s", username)
        exception_detail = f"{type(exc).__name__}: {exc}"[:500]
        return _redirect(
            "/register",
            error=RegisterError.INVALID_OR_DUPLICATE,
            detail=exception_detail
        )
    except (BotoCoreError, ClientError) as exc:
        logger.exception("Registration persistence failed for username=%s", username)
        exception_detail = f"{type(exc).__name__}: {exc}"[:500]
        return _redirect(
            "/register",
            error=RegisterError.SYSTEM_ERROR,
            detail=exception_detail,
        )

    if not user:
        logger.warning("Registration rejected: duplicate or invalid username=%s", username)
        return _redirect(
            "/register",
            error=RegisterError.INVALID_OR_DUPLICATE,
            detail="Username, email, or WhatsApp number already registered or invalid.",
        )

    if user.email:
        issue_email_verification(user)
    return _redirect("/login", registered="1")


@router.get("/logout")
def logout(session: str = Cookie(default=None)):
    if session:
        session_repository.delete_session(session)
        logger.info("Logout completed")
    response = RedirectResponse(url="/shop/all", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(key="session")
    return response
