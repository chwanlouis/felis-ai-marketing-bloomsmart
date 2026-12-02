from decimal import Decimal
from fastapi import APIRouter, Cookie, Form, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from repository.product import product_repository
from repository.user import Role, user_repository
from models.product import ProductType, parse_product_types
from tools.permissions import Permission, has_permission
from services.cart_service import (
    cart_map as _cart_map,
    format_quantity as _format_quantity,
    get_cart_lines,
    quantity_step as _quantity_step,
    save_cart as _save_cart,
    validate_quantity as _validate_quantity,
)
from ._helpers import (
    get_active_session as _get_active_session,
    render_shop_page as _render_shop_page,
    require_session as _require_session,
)

router = APIRouter()
PRODUCT_TYPES = tuple(product_type.value for product_type in ProductType)


def _product_view(product: dict) -> dict[str, object]:
    price = Decimal(str(product.get("price", 0))).quantize(Decimal("0.01"))
    return {
        "id": str(product.get("id", "")),
        "name": str(product.get("cn_name") or product.get("en_name") or "未命名產品"),
        "en_name": str(product.get("en_name", "")),
        "description": str(product.get("product_description", "") or ""),
        "unit": str(product.get("unit", "") or "件"),
        "price": price,
        "photo_url": str(product.get("photo_url", "") or "").split("|")[0].strip(),
        "quantity_step": _quantity_step(str(product.get("unit", ""))),
    }


def _guest_cart_product_view(product: dict) -> dict[str, object]:
    view = _product_view(product)
    view["price"] = format(view["price"], ".2f")
    view["is_suspended"] = bool(product.get("is_suspend", False))
    return view


@router.get("/shop", response_class=HTMLResponse)
def shop_root():
    return RedirectResponse(url="/shop/all", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/shop/cart/add")
def add_to_cart(
    product_id: str = Form(...),
    quantity: Decimal = Form(default=Decimal("1"), gt=0, le=99),
    session: str = Cookie(default=None),
):
    result, response = _require_session(session)
    if response:
        return response
    active_session, _ = result
    product = product_repository.get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    if product.get("is_suspend") is True:
        raise HTTPException(status_code=400, detail="Product is suspended")
    try:
        quantity = _validate_quantity(quantity, str(product.get("unit", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    cart = _cart_map(active_session)
    cart[product_id] = min(cart.get(product_id, Decimal("0")) + quantity, Decimal("99"))
    if not _save_cart(active_session, cart):
        raise HTTPException(status_code=500, detail="Unable to update shopping cart")
    return RedirectResponse(url="/shop/cart", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/shop/cart", response_class=HTMLResponse)
def cart_page(session: str = Cookie(default=None)) -> HTMLResponse:
    active_session, user = _get_active_session(session)
    if not active_session or not user:
        products = [
            _guest_cart_product_view(product)
            for product in product_repository.list_products()
        ]
        return _render_shop_page(
            "購物車",
            "cart",
            None,
            is_authenticated=False,
            guest_cart_products=products,
        )

    lines, total = get_cart_lines(active_session)
    customer_options = []
    if has_permission(user, Permission.ORDER_CREATE_ANY):
        customer_options = [
            customer
            for customer in user_repository.list_users()
            if (
                customer.is_active
                and customer.is_validated
                and customer.role == Role.CUSTOMER.value
            )
        ]
    line_views = [
        {
            "name": line.name,
            "unit_price": line.unit_price,
            "product_id": line.product_id,
            "quantity": _format_quantity(line.quantity),
            "quantity_step": _quantity_step(line.unit),
            "subtotal": line.subtotal,
            "is_suspended": line.is_suspended,
        }
        for line in lines
    ]
    return _render_shop_page(
        "購物車",
        "cart",
        user,
        lines=line_views,
        total=total,
        has_suspended=any(line.is_suspended for line in lines),
        customer_options=customer_options,
        is_authenticated=True,
    )


@router.post("/shop/cart/update")
def update_cart(
    product_id: str = Form(...),
    quantity: Decimal = Form(..., ge=0, le=99),
    session: str = Cookie(default=None),
):
    result, response = _require_session(session)
    if response:
        return response
    active_session, _ = result
    cart = _cart_map(active_session)
    if quantity:
        product = product_repository.get_product(product_id)
        if not product:
            raise HTTPException(status_code=404, detail="Product not found")
        try:
            cart[product_id] = _validate_quantity(quantity, str(product.get("unit", "")))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        cart.pop(product_id, None)
    if not _save_cart(active_session, cart):
        raise HTTPException(status_code=500, detail="Unable to update shopping cart")
    return RedirectResponse(url="/shop/cart", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/shop/cart/delete")
def delete_cart_item(
    product_id: str = Form(...),
    session: str = Cookie(default=None),
):
    result, response = _require_session(session)
    if response:
        return response
    active_session, _ = result
    cart = _cart_map(active_session)
    cart.pop(product_id, None)
    if not _save_cart(active_session, cart):
        raise HTTPException(status_code=500, detail="Unable to delete cart item")
    return RedirectResponse(url="/shop/cart", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/shop/{product_type:path}", response_class=HTMLResponse)
def shop_page(
    product_type: str = "all",
    session: str = Cookie(default=None),
):
    _, user = _get_active_session(session)
    products = [
        product
        for product in product_repository.list_products()
        if product.get("is_suspend") is not True
    ]
    selected_type = product_type if product_type in PRODUCT_TYPES else "all"
    product_views = [
        _product_view(product)
        for product in products
        if selected_type == "all"
        or selected_type in parse_product_types(product.get("product_type", ""))
    ]
    available_types = [
        product_type
        for product_type in PRODUCT_TYPES
        if any(
            product_type in parse_product_types(product.get("product_type", ""))
            for product in products
        )
    ]
    return _render_shop_page(
        "網上商店",
        "shop",
        user,
        products=product_views,
        selected_type=selected_type,
        product_types=available_types,
        is_authenticated=user is not None,
    )
