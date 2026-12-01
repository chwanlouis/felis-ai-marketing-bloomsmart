from fastapi import APIRouter, Form, HTTPException, Query, status
from fastapi.responses import HTMLResponse, RedirectResponse

from models.user import UserModel, UserRole
from routes.auth import create_password_reset_url, issue_email_verification
from repository.user import user_repository
from services.customer_service import search_customers
from services.whatsapp_redirect import whatsapp_redirect_service
from tools.roles import CustomerManager, CustomerReader
from tools.webpage import render_content_template, render_page


router = APIRouter()

CUSTOMER_NOTICES = {
    "validated": ("帳戶已驗證。", "success"),
    "suspended": ("帳戶已停用。", "success"),
    "activated": ("帳戶已啟用。", "success"),
    "phone_updated": ("WhatsApp 電話號碼已更新。", "success"),
    "phone_updated_revalidate": (
        "WhatsApp 電話號碼已更新；帳戶需重新驗證後才可登入。",
        "success",
    ),
    "contact_updated": ("客戶聯絡資料已更新。", "success"),
    "contact_updated_revalidate": (
        "客戶聯絡資料已更新；WhatsApp 電話號碼變更後，帳戶需重新驗證才可登入。",
        "success",
    ),
    "email_verification_failed": (
        "電郵已更新但驗證信未能發送；請稍後重新發送驗證信。",
        "error",
    ),
    "email_verification_failed_revalidate": (
        "聯絡資料已更新，但驗證信未能發送；請稍後重新發送。WhatsApp 電話號碼變更後，帳戶需重新驗證。",
        "error",
    ),
    "email_verification_sent": (
        "聯絡資料已更新；新的電郵驗證信已發送。",
        "success",
    ),
    "email_verification_sent_revalidate": (
        "聯絡資料已更新；新的電郵驗證信已發送，WhatsApp 電話號碼變更後帳戶需重新驗證。",
        "success",
    ),
    "password_reset_unavailable": (
        "無法產生密碼重設連結；請確認帳戶已啟用及驗證，或稍後再試。",
        "error",
    ),
    "invalid_whatsapp": ("客戶的 WhatsApp 電話號碼無效。", "error"),
    "invalid_email": ("電郵地址格式不正確。", "error"),
    "duplicate_email": ("此電郵地址已被其他用戶使用。", "error"),
    "invalid_phone": ("電話號碼格式不正確，請輸入 8 位香港手機號碼。", "error"),
    "duplicate_phone": ("此 WhatsApp 電話號碼已被其他用戶使用。", "error"),
}


def _require_customer(user_id: str) -> UserModel:
    customer = user_repository.get_user_by_id(user_id)
    if not customer or customer.role != UserRole.CUSTOMER:
        raise HTTPException(status_code=404, detail="Customer not found")
    return customer


def _customer_redirect(notice: str) -> RedirectResponse:
    return RedirectResponse(
        url=f"/customers?notice={notice}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/customers", response_class=HTMLResponse)
def customers_page(
    current_user: CustomerReader,
    query: str = Query(default="", alias="q", max_length=100),
    notice: str = Query(default=""),
) -> HTMLResponse:
    customers = search_customers(user_repository.list_users(), query)
    customer_views = [
        {
            "user_id": customer.user_id,
            "username": customer.username,
            "email": customer.email or "",
            "phone_number": customer.phone_number,
            "phone_input": customer.phone_number[-8:],
            "is_active": customer.is_active,
            "is_validated": customer.is_validated,
            "is_email_verified": customer.is_email_verified,
        }
        for customer in customers
    ]
    notice_key = notice if notice in CUSTOMER_NOTICES else ""
    customer_notice = None
    if notice_key:
        message, kind = CUSTOMER_NOTICES[notice_key]
        customer_notice = {"message": message, "kind": kind}
    content = render_content_template(
        "customers.html",
        query=query,
        customers=customer_views,
        notice=customer_notice,
    )
    return HTMLResponse(
        render_page(
            "客戶管理",
            "customers",
            content,
            current_user=current_user,
        )
    )


@router.post("/customers/{user_id}/phone")
def update_customer_phone(
    current_user: CustomerManager,
    user_id: str,
    phone_number: str = Form(...),
) -> RedirectResponse:
    _require_customer(user_id)
    result = user_repository.update_phone_number(user_id, phone_number)
    if result == "invalid":
        return _customer_redirect("invalid_phone")
    if result == "duplicate":
        return _customer_redirect("duplicate_phone")
    if result == "not_found":
        raise HTTPException(status_code=404, detail="Customer not found")
    if result == "failed":
        raise HTTPException(status_code=500, detail="Unable to update customer phone number")
    if result == "updated_revalidate":
        return _customer_redirect("phone_updated_revalidate")
    return _customer_redirect("phone_updated")


@router.post("/customers/{user_id}/contact")
def update_customer_contact(
    current_user: CustomerManager,
    user_id: str,
    email: str = Form(default=""),
    phone_number: str = Form(...),
) -> RedirectResponse:
    customer = _require_customer(user_id)
    normalized_email = email.strip().lower() or None
    email_changed = customer.email != normalized_email
    result = user_repository.update_customer_contact(user_id, email, phone_number)
    if result == "invalid_email":
        return _customer_redirect("invalid_email")
    if result == "duplicate_email":
        return _customer_redirect("duplicate_email")
    if result == "invalid_phone":
        return _customer_redirect("invalid_phone")
    if result == "duplicate_phone":
        return _customer_redirect("duplicate_phone")
    if result == "not_found":
        raise HTTPException(status_code=404, detail="Customer not found")
    if result == "failed":
        raise HTTPException(status_code=500, detail="Unable to update customer contact information")

    phone_changed = result == "updated_revalidate"
    if email_changed and normalized_email:
        updated_customer = user_repository.get_user_by_id(user_id)
        if not updated_customer or not issue_email_verification(updated_customer):
            return _customer_redirect(
                "email_verification_failed_revalidate"
                if phone_changed
                else "email_verification_failed"
            )
        return _customer_redirect(
            "email_verification_sent_revalidate"
            if phone_changed
            else "email_verification_sent"
        )
    return _customer_redirect("contact_updated_revalidate" if phone_changed else "contact_updated")


@router.post("/customers/{user_id}/validate")
def validate_customer(
    current_user: CustomerManager,
    user_id: str,
) -> RedirectResponse:
    _require_customer(user_id)
    if not user_repository.update_validation_status(user_id, True):
        raise HTTPException(status_code=500, detail="Unable to validate customer")
    return _customer_redirect("validated")


@router.post("/customers/{user_id}/suspend")
def suspend_customer(
    current_user: CustomerManager,
    user_id: str,
) -> RedirectResponse:
    _require_customer(user_id)
    if not user_repository.update_active_status(user_id, False):
        raise HTTPException(status_code=500, detail="Unable to suspend customer")
    return _customer_redirect("suspended")


@router.post("/customers/{user_id}/activate")
def activate_customer(
    current_user: CustomerManager,
    user_id: str,
) -> RedirectResponse:
    _require_customer(user_id)
    if not user_repository.update_active_status(user_id, True):
        raise HTTPException(status_code=500, detail="Unable to activate customer")
    return _customer_redirect("activated")


@router.post("/customers/{user_id}/password-reset-whatsapp")
def send_password_reset_link_via_whatsapp(
    current_user: CustomerManager,
    user_id: str,
) -> RedirectResponse:
    customer = _require_customer(user_id)
    phone_number = user_repository.normalize_phone_number(customer.phone_number)
    if not phone_number:
        return _customer_redirect("invalid_whatsapp")

    link = create_password_reset_url(customer, admin_issued=True)
    if not link:
        return _customer_redirect("password_reset_unavailable")

    message = (
        "請使用以下連結重設 Bloomsmart 密碼（30 分鐘內有效）：\n"
        f"{link}"
    )
    return whatsapp_redirect_service.create_redirect_response(phone_number, message)
