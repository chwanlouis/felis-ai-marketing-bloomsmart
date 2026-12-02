from urllib.parse import urlencode
from fastapi import status
from fastapi.responses import RedirectResponse
from guiderail.service import ServiceBaseClass


class WhatsAppRedirectService(ServiceBaseClass):
    def create_redirect_response(
        self,
        phone_number: str,
        message: str,
    ) -> RedirectResponse:
        recipient = phone_number.strip().removeprefix("+")
        if not recipient.isdigit():
            raise ValueError("A valid WhatsApp phone number is required")
        if not message.strip():
            raise ValueError("A WhatsApp message is required")
        redirect_url = f"https://wa.me/{recipient}?{urlencode({'text': message})}"
        response = RedirectResponse(
            redirect_url,
            status_code=status.HTTP_303_SEE_OTHER,
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


whatsapp_redirect_service = WhatsAppRedirectService()
