from email.message import EmailMessage

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from tools.env_handler import environment_handler
from tools.logger import get_logger


logger = get_logger(__name__)
ses_client = boto3.client("sesv2", region_name=environment_handler.AWS_REGION)


class EmailDeliveryError(RuntimeError):
    pass


def send_email(
    recipient: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    attachment: bytes | None = None,
    attachment_filename: str = "",
) -> None:
    sender = environment_handler.EMAIL_FROM_ADDRESS.strip()
    if not sender:
        raise EmailDeliveryError("EMAIL_FROM_ADDRESS is not configured")
    if not recipient.strip():
        raise ValueError("An email recipient is required")
    if attachment is not None and not attachment_filename:
        raise ValueError("An attachment filename is required")

    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(text_body)
    if html_body:
        message.add_alternative(html_body, subtype="html")
    if attachment is not None:
        message.add_attachment(
            attachment,
            maintype="application",
            subtype="pdf",
            filename=attachment_filename,
        )

    try:
        ses_client.send_email(
            FromEmailAddress=sender,
            Destination={"ToAddresses": [recipient]},
            Content={"Raw": {"Data": message.as_bytes()}},
        )
    except (BotoCoreError, ClientError) as exc:
        logger.exception("SES email delivery failed")
        raise EmailDeliveryError("Unable to send email") from exc