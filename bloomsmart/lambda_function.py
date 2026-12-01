import asyncio
import os
from typing import Any
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from mangum import Mangum
from routes.auth import router as auth_router
from tools.webpage import APP_ICON_URL
from routes.products import router as products_router
from routes.whatsapp import router as whatsapp_router
from routes.shop import router as shop_router
from routes.customers import router as customers_router
from tools.logger import get_logger
from services.product_pdf_jobs import handle_product_pdf_sqs_event


logger = get_logger(__name__)
app = FastAPI(title="Felis AI Marketing - Workspace")
app.mount(
    "/static",
    StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static")),
    name="static",
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> PlainTextResponse:
    logger.exception(
        "Unhandled exception while processing %s %s",
        request.method,
        request.url.path,
    )
    return PlainTextResponse(
        f"{type(exc).__name__}: {exc}",
        status_code=500,
    )


@app.exception_handler(HTTPException)
async def http_exception_handler_for_browser_authentication(
    request: Request,
    exc: HTTPException,
) -> Response:
    if "text/html" in request.headers.get("accept", "").lower():
        if exc.status_code == 401:
            return RedirectResponse(url="/login", status_code=303)
        if exc.status_code == 403:
            return RedirectResponse(url="/shop/all", status_code=303)
    return await http_exception_handler(request, exc)


# Web App Manifest for Android & PWA
@app.get("/manifest.json", response_class=JSONResponse)
def get_manifest():
    return {
        "name": "Felis AI 工作區",
        "short_name": "Felis AI",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0b0f19",
        "theme_color": "#111827",
        "icons": [
            {
                "src": APP_ICON_URL,
                "sizes": "192x192",
                "type": "image/jpeg",
                "purpose": "any maskable"
            },
            {
                "src": APP_ICON_URL,
                "sizes": "512x512",
                "type": "image/jpeg",
                "purpose": "any maskable"
            }
        ]
    }

# Include Routers
app.include_router(auth_router)
app.include_router(products_router)
app.include_router(whatsapp_router)
app.include_router(shop_router)
app.include_router(customers_router)

handler = Mangum(app)


def lambda_handler(event: dict[str, Any], context: Any) -> Any:
    """Event loop wrapper for Python 3.14+ compatibility"""
    logger.info("Lambda request received")
    records = event.get("Records")
    if (
        isinstance(records, list)
        and records
        and isinstance(records[0], dict)
        and records[0].get("eventSource") == "aws:sqs"
    ):
        return handle_product_pdf_sqs_event(event)

    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError("Loop is closed")
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return handler(event, context)
