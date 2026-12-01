from urllib.parse import parse_qs, urlsplit

import pytest

from services.whatsapp_redirect import WhatsAppRedirectService


def test_create_redirect_response_encodes_message() -> None:
    service = WhatsAppRedirectService()

    response = service.create_redirect_response(
        "+85261234567",
        "Reset your password: https://shop.example",
    )
    parsed_url = urlsplit(response.headers["location"])

    assert response.status_code == 303
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert parsed_url.scheme == "https"
    assert parsed_url.netloc == "wa.me"
    assert parsed_url.path == "/85261234567"
    assert parse_qs(parsed_url.query) == {
        "text": ["Reset your password: https://shop.example"]
    }


@pytest.mark.parametrize(
    ("phone_number", "message"),
    [
        ("not-a-number", "Hello"),
        ("+85261234567", ""),
    ],
)
def test_create_chat_url_rejects_invalid_input(
    phone_number: str,
    message: str,
) -> None:
    service = WhatsAppRedirectService()

    with pytest.raises(ValueError):
        service.create_redirect_response(phone_number, message)
