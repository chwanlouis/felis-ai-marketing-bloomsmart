from fastapi import status
from fastapi.responses import HTMLResponse, RedirectResponse

from models.session import SessionModel
from models.user import UserModel
from repository.session import session_repository
from repository.user import Role, user_repository
from tools.webpage import render_content_template, render_page


def get_active_session(
    session_id: str | None,
) -> tuple[SessionModel | None, UserModel | None]:
    session = session_repository.get_valid_session(session_id or "")
    if not session:
        return None, None
    user = user_repository.get_user_by_id(session.user_id)
    if (
        not user
        or not user.is_active
        or not user.is_validated
        or user.auth_version != session.auth_version
    ):
        session_repository.delete_session(session.session_id)
        return None, None
    return session, user


def require_session(
    session_id: str | None,
) -> tuple[tuple[SessionModel, UserModel] | None, RedirectResponse | None]:
    session, user = get_active_session(session_id)
    if not session or not user:
        return None, RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    return (session, user), None


def require_admin(
    session_id: str | None,
) -> tuple[tuple[SessionModel, UserModel] | None, RedirectResponse | None]:
    result, response = require_session(session_id)
    if response:
        return None, response
    assert result is not None
    session, user = result
    if user.role not in {Role.ROOT.value, Role.ADMIN.value}:
        return None, RedirectResponse(url="/shop/all", status_code=status.HTTP_303_SEE_OTHER)
    return (session, user), None


def render_shop_page(
    title: str,
    page_kind: str,
    current_user: UserModel | None,
    **context: object,
) -> HTMLResponse:
    content = render_content_template(
        "shop.html",
        page_kind=page_kind,
        **context,
    )
    return HTMLResponse(
        render_page(title, "shop", content, current_user=current_user)
    )


def render_order_page(
    title: str,
    page_kind: str,
    current_user: UserModel,
    **context: object,
) -> HTMLResponse:
    content = render_content_template(
        "order.html",
        page_kind=page_kind,
        **context,
    )
    return HTMLResponse(
        render_page(title, "shop", content, current_user=current_user)
    )
