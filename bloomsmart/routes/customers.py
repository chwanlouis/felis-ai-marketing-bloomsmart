from fastapi import APIRouter, Form, HTTPException, Query, status
from fastapi.responses import HTMLResponse, RedirectResponse

from models.user import UserModel, UserRole
from repository.user import user_repository
from services.customer_service import search_customers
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
