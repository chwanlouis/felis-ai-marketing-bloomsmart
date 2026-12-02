import time
import uuid
from decimal import Decimal

from fastapi import APIRouter, Cookie, Form, HTTPException, Query, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from botocore.exceptions import BotoCoreError, ClientError

from models.order import OrderModel
from models.user import UserModel
from repository.order import order_repository
from repository.product import product_repository
from repository.user import Role, user_repository
from services.brevo import EmailDeliveryError, email_service
from services.cart_service import build_order_items, get_cart_lines, save_cart
from services.invoice_pdf import build_invoice_pdf
from services.order_service import update_final_weights, validate_status_transition
from services.whatsapp_redirect import whatsapp_redirect_service
from tools.env_handler import environment_handler
from tools.logger import get_logger
from tools.permissions import Permission, has_permission
from tools.s3_client import s3_client

from ._helpers import render_order_page, render_shop_page, require_admin, require_session

router = APIRouter()
logger = get_logger(__name__)
ORDER_STATUSES = ("pending", "confirmed", "delivered", "completed", "cancelled")
STATUS_LABELS = {
    "pending": "待處理",
    "confirmed": "已確認",
    "delivered": "已送達",
    "completed": "已完成",
    "cancelled": "已取消",
}
INVOICE_EMAIL_STATUS_LABELS = {
    "not_sent": "尚未發送",
    "sending": "發送中",
    "sent": "已發送",
    "failed": "發送失敗",
    "skipped": "未發送（客戶電郵未驗證）",
}
INVOICE_DOWNLOAD_URL_TTL_SECONDS = 3600


def _send_invoice(order_id: str) -> str:
    order = order_repository.get_by_id(order_id)
    if not order or order.status != "confirmed":
        return "failed"
    customer = user_repository.get_user_by_id(order.user_id)
    if not customer or not customer.email or not customer.is_email_verified:
        if not order_repository.update_invoice_email_status(order_id, "skipped"):
            logger.error("Could not record skipped invoice email: order_id=%s", order_id)
            return "failed"
        return "skipped"
    if not order_repository.update_invoice_email_status(order_id, "sending"):
        logger.error("Could not record invoice email start: order_id=%s", order_id)
        return "failed"

    try:
        pdf = build_invoice_pdf(order, customer)
        email_service.send_email(
            customer.email,
            f"Bloomsmart 訂單發票 {order.order_id[:8]}",
            f"訂單 {order.order_id} 已確認，發票 PDF 隨附於此電郵。",
            f"<p>訂單 {order.order_id} 已確認，發票 PDF 隨附於此電郵。</p>",
            attachment=pdf,
            attachment_filename=f"invoice-{order.order_id[:8]}.pdf",
        )
    except (EmailDeliveryError, ArithmeticError, OSError, ValueError):
        logger.exception("Invoice email delivery failed: order_id=%s", order_id)
        if not order_repository.update_invoice_email_status(order_id, "failed"):
            logger.error("Could not record invoice email failure: order_id=%s", order_id)
        return "failed"

    if not order_repository.update_invoice_email_status(
        order_id,
        "sent",
        int(time.time()),
    ):
        logger.error("Invoice email sent but status could not be recorded: order_id=%s", order_id)
        return "failed"
    return "sent"


@router.post("/shop/checkout")
def checkout(
    target_user_id: str = Form(default=""),
    session: str | None = Cookie(default=None),
) -> RedirectResponse:
    result, response = require_session(session)
    if response:
        return response
    assert result is not None
    active_session, user = result
    lines, _ = get_cart_lines(active_session)
    if any(line.is_suspended for line in lines):
        raise HTTPException(
            status_code=400,
            detail="Suspended products cannot be checked out",
        )
    order_user = user
    if has_permission(user, Permission.ORDER_CREATE_ANY):
        target_user = user_repository.get_user_by_id(target_user_id.strip())
        if (
            not target_user
            or not target_user.is_active
            or not target_user.is_validated
            or target_user.role != Role.CUSTOMER.value
        ):
            raise HTTPException(status_code=400, detail="A valid customer is required")
        order_user = target_user
    items, total = build_order_items(active_session)
    if not items:
        return RedirectResponse(url="/shop/cart", status_code=status.HTTP_303_SEE_OTHER)
    order = OrderModel(
        order_id=str(uuid.uuid4()),
        user_id=order_user.user_id,
        username=order_user.username,
        items=items,
        total=total,
        created_at=int(time.time()),
    )
    if not order_repository.create_order(order) or not save_cart(active_session, {}):
        raise HTTPException(status_code=500, detail="Unable to create order")
    logger.info("Order created: order_id=%s user_id=%s", order.order_id, order_user.user_id)
    if has_permission(user, Permission.ORDER_CREATE_ANY):
        return RedirectResponse(url="/orders", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse(
        url=f"/shop/orders/{order.order_id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/shop/orders", response_class=HTMLResponse)
def customer_orders(
    session: str | None = Cookie(default=None),
) -> Response:
    result, response = require_session(session)
    if response:
        return response
    assert result is not None
    _, user = result
    order_views = []
    for order in order_repository.list_orders():
        if order.user_id != user.user_id:
            continue
        order_views.append({
            "order_id": order.order_id,
            "short_id": order.order_id[:8],
            "created_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(order.created_at)),
            "total": order.total,
            "status_label": STATUS_LABELS.get(order.status, order.status),
            "items": [
                {
                    "name": str(item.get("name", "未命名產品")),
                    "quantity": item.get("quantity"),
                    "actual_weight": item.get("actual_weight"),
                    "weight_unit": str(item.get("weight_unit", "")),
                }
                for item in order.items
            ],
        })
    return render_order_page(
        "我的訂單",
        "customer_orders",
        user,
        orders=order_views,
    )


@router.get("/shop/orders/{order_id}", response_class=HTMLResponse)
def order_confirmation(
    order_id: str,
    session: str | None = Cookie(default=None),
) -> Response:
    result, response = require_session(session)
    if response:
        return response
    assert result is not None
    _, user = result
    order = order_repository.get_by_id(order_id)
    if not order or order.user_id != user.user_id:
        raise HTTPException(status_code=404, detail="Order not found")
    item_views = []
    for item in order.items:
        product = product_repository.get_product(str(item.get("product_id", "")))
        photo_url = str(product.get("photo_url", "") if product else "").split("|")[0].strip()
        item_views.append({
            "name": str(item.get("name", "未命名產品")),
            "photo_url": photo_url,
            "quantity": item.get("quantity", 0),
            "actual_weight": item.get("actual_weight"),
            "weight_unit": str(item.get("weight_unit", "")),
            "line_total": Decimal(str(item.get("line_total", 0))).quantize(Decimal("0.01")),
        })
    order_view = {
        "order_id": order.order_id,
        "status_label": STATUS_LABELS.get(order.status, order.status),
        "total": order.total,
        "items": item_views,
    }
    return render_order_page(
        "訂單已提交",
        "order_confirmation",
        user,
        order=order_view,
    )


@router.get("/orders", response_class=HTMLResponse)
def admin_orders(
    session: str | None = Cookie(default=None),
    invoice: str = Query(default=""),
) -> Response:
    result, response = require_admin(session)
    if response:
        return response
    assert result is not None
    _, user = result
    order_views = []
    for order in order_repository.list_orders():
        customer = user_repository.get_user_by_id(order.user_id)
        phone_number = (
            user_repository.normalize_phone_number(customer.phone_number)
            if customer
            else ""
        )
        order_views.append({
            "order_id": order.order_id,
            "short_id": order.order_id[:8],
            "username": order.username,
            "total": order.total,
            "status": order.status,
            "invoice_email_status": order.invoice_email_status,
            "invoice_email_status_label": INVOICE_EMAIL_STATUS_LABELS.get(
                order.invoice_email_status,
                order.invoice_email_status,
            ),
            "has_whatsapp": bool(phone_number),
            "items": [
                {
                    "name": str(item.get("name", "未命名產品")),
                    "actual_weight": item.get("actual_weight"),
                    "weight_unit": str(item.get("weight_unit", "")),
                    "unit": str(
                        (product_repository.get_product(str(item.get("product_id", ""))) or {})
                        .get("unit", "")
                    ),
                }
                for item in order.items
            ],
        })
    return render_order_page(
        "訂單管理",
        "admin_orders",
        user,
        orders=order_views,
        statuses=tuple(STATUS_LABELS.items()),
        invoice_message={
            "sent": "發票已發送至已驗證的客戶電郵地址。",
            "skipped": "未發送發票：客戶沒有已驗證的電郵地址。",
            "failed": "發票電郵發送失敗，請檢查設定後重試。",
        }.get(invoice, ""),
    )


@router.post("/orders/{order_id}/weight")
def update_order_weight(
    order_id: str,
    actual_weight: list[str] = Form(default=[]),
    session: str | None = Cookie(default=None),
) -> RedirectResponse:
    _, response = require_admin(session)
    if response:
        return response
    order = order_repository.get_by_id(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    try:
        updated_items, total = update_final_weights(
            order,
            actual_weight,
            product_repository.get_product,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not order_repository.update_items_and_total(order_id, updated_items, total):
        raise HTTPException(status_code=500, detail="Unable to update final weight and total")
    return RedirectResponse(url="/orders", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/orders/{order_id}/status")
def update_order_status(
    order_id: str,
    status_value: str = Form(..., alias="status"),
    session: str | None = Cookie(default=None),
) -> RedirectResponse:
    _, response = require_admin(session)
    if response:
        return response
    order = order_repository.get_by_id(order_id)
    if status_value not in ORDER_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid order status")
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    try:
        validate_status_transition(order, status_value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not order_repository.update_status(order_id, status_value):
        raise HTTPException(status_code=500, detail="Unable to update order")
    if status_value == "confirmed":
        invoice_result = _send_invoice(order_id)
        return RedirectResponse(
            url=f"/orders?invoice={invoice_result}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(url="/orders", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/orders/{order_id}/invoice")
def resend_order_invoice(
    order_id: str,
    session: str | None = Cookie(default=None),
) -> RedirectResponse:
    _, response = require_admin(session)
    if response:
        return response
    order = order_repository.get_by_id(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != "confirmed":
        raise HTTPException(status_code=400, detail="Only confirmed orders have invoices")
    invoice_result = _send_invoice(order_id)
    return RedirectResponse(
        url=f"/orders?invoice={invoice_result}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/orders/{order_id}/invoice/whatsapp")
def send_invoice_via_whatsapp(
    order_id: str,
    session: str | None = Cookie(default=None),
) -> RedirectResponse:
    _, response = require_admin(session)
    if response:
        return response
    order = order_repository.get_by_id(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != "confirmed":
        raise HTTPException(status_code=400, detail="Only confirmed orders have invoices")
    customer = user_repository.get_user_by_id(order.user_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")
    phone_number = user_repository.normalize_phone_number(customer.phone_number)
    if not phone_number:
        raise HTTPException(status_code=400, detail="Customer has no valid WhatsApp number")
    bucket_name = environment_handler.S3_BUCKET_NAME
    if not bucket_name:
        logger.error("S3 bucket is not configured for invoice downloads")
        raise HTTPException(status_code=503, detail="Invoice downloads are unavailable")
    filename = f"invoice-{order.order_id[:8]}.pdf"
    object_key = f"invoice-downloads/{order.order_id}/{filename}"
    try:
        pdf = build_invoice_pdf(order, customer)
        s3_client.put_object(
            Bucket=bucket_name,
            Key=object_key,
            Body=pdf,
            ContentType="application/pdf",
            ContentDisposition=f'attachment; filename="{filename}"',
            CacheControl="no-store",
        )
        download_url = s3_client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": bucket_name,
                "Key": object_key,
                "ResponseContentType": "application/pdf",
                "ResponseContentDisposition": f'attachment; filename="{filename}"',
            },
            ExpiresIn=INVOICE_DOWNLOAD_URL_TTL_SECONDS,
        )
    except (BotoCoreError, ClientError, OSError, ValueError, ArithmeticError) as exc:
        logger.exception("Unable to create invoice download: order_id=%s", order_id)
        raise HTTPException(
            status_code=500,
            detail="Unable to prepare invoice download",
        ) from exc
    message = (
        f"您好，這是訂單 {order.order_id[:8]} 的發票 PDF 下載連結"
        f"（有效一小時）：{download_url}"
    )
    return whatsapp_redirect_service.create_redirect_response(phone_number, message)
