import base64
import json
import urllib.error
import urllib.request
from guiderail.service import ServiceBaseClass
from tools.env_handler import environment_handler
from tools.logger import get_logger


logger = get_logger(__name__)
BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


class EmailDeliveryError(RuntimeError):
    pass


class BrevoEmailService(ServiceBaseClass):
    def send_email(
        self,
        recipient: str,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        attachment: bytes | None = None,
        attachment_filename: str = "",
    ) -> None:
        api_key = environment_handler.BREVO_API_KEY.strip()
        sender_email = environment_handler.BREVO_SENDER_EMAIL.strip()
        if not api_key:
            raise EmailDeliveryError("BREVO_API_KEY is not configured")
        if not sender_email:
            raise EmailDeliveryError("BREVO_SENDER_EMAIL is not configured")
        if not recipient.strip():
            raise ValueError("An email recipient is required")
        if attachment is not None and not attachment_filename:
            raise ValueError("An attachment filename is required")

        payload: dict[str, object] = {
            "sender": {
                "name": environment_handler.BREVO_SENDER_NAME.strip() or "BloomSmart",
                "email": sender_email,
            },
            "to": [{"email": recipient.strip()}],
            "subject": subject,
            "textContent": text_body,
        }
        if html_body:
            payload["htmlContent"] = html_body
        if attachment is not None:
            payload["attachment"] = [
                {
                    "name": attachment_filename,
                    "content": base64.b64encode(attachment).decode("ascii"),
                }
            ]

        request = urllib.request.Request(
            BREVO_API_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "accept": "application/json",
                "api-key": api_key,
                "content-type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                response.read()
        except urllib.error.HTTPError as exc:
            logger.exception("Brevo rejected email: status=%s", exc.code)
            raise EmailDeliveryError("Unable to send email through Brevo") from exc
        except (urllib.error.URLError, OSError) as exc:
            logger.exception("Brevo email delivery failed")
            raise EmailDeliveryError("Unable to send email through Brevo") from exc


email_service = BrevoEmailService()
