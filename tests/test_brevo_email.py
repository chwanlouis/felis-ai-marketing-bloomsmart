import base64
import io
import json
import urllib.error
import urllib.request

import pytest

from services import brevo


def _set_brevo_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brevo.environment_handler, "BREVO_API_KEY", "test-api-key")
    monkeypatch.setattr(
        brevo.environment_handler,
        "BREVO_SENDER_EMAIL",
        "noreply@example.com",
    )
    monkeypatch.setattr(brevo.environment_handler, "BREVO_SENDER_NAME", "Bloomsmart")


def test_send_email_builds_brevo_payload_and_encodes_attachment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[urllib.request.Request, float]] = []

    def fake_urlopen(
        request: urllib.request.Request,
        timeout: float,
    ) -> io.BytesIO:
        captured.append((request, timeout))
        return io.BytesIO(b'{"messageId":"test-id"}')

    _set_brevo_configuration(monkeypatch)
    monkeypatch.setattr(brevo.urllib.request, "urlopen", fake_urlopen)

    brevo.email_service.send_email(
        "customer@example.com",
        "Invoice",
        "Your invoice is attached.",
        "<p>Your invoice is attached.</p>",
        attachment=b"%PDF-test",
        attachment_filename="invoice.pdf",
    )

    request, timeout = captured[0]
    payload = json.loads(request.data.decode("utf-8"))
    assert request.full_url == brevo.BREVO_API_URL
    assert request.get_method() == "POST"
    assert {
        key.lower(): value
        for key, value in request.headers.items()
    }["api-key"] == "test-api-key"
    assert timeout == 15
    assert payload["sender"] == {
        "name": "Bloomsmart",
        "email": "noreply@example.com",
    }
    assert payload["to"] == [{"email": "customer@example.com"}]
    assert payload["subject"] == "Invoice"
    assert payload["textContent"] == "Your invoice is attached."
    assert payload["htmlContent"] == "<p>Your invoice is attached.</p>"
    assert payload["attachment"] == [
        {
            "name": "invoice.pdf",
            "content": base64.b64encode(b"%PDF-test").decode("ascii"),
        }
    ]


def test_send_email_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brevo.environment_handler, "BREVO_API_KEY", "")

    with pytest.raises(brevo.EmailDeliveryError, match="BREVO_API_KEY"):
        brevo.email_service.send_email(
            "customer@example.com",
            "Subject",
            "Body",
        )


def test_send_email_requires_brevo_sender_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(brevo.environment_handler, "BREVO_API_KEY", "test-api-key")
    monkeypatch.setattr(brevo.environment_handler, "BREVO_SENDER_EMAIL", "")

    with pytest.raises(brevo.EmailDeliveryError, match="BREVO_SENDER_EMAIL"):
        brevo.email_service.send_email(
            "customer@example.com",
            "Subject",
            "Body",
        )


def test_send_email_wraps_brevo_http_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_brevo_configuration(monkeypatch)

    def fail_urlopen(
        _request: urllib.request.Request,
        timeout: float,
    ) -> io.BytesIO:
        raise urllib.error.HTTPError(
            brevo.BREVO_API_URL,
            401,
            "Unauthorized",
            hdrs=None,
            fp=io.BytesIO(b'{"message":"invalid key"}'),
        )

    monkeypatch.setattr(brevo.urllib.request, "urlopen", fail_urlopen)

    with pytest.raises(brevo.EmailDeliveryError, match="Brevo"):
        brevo.email_service.send_email(
            "customer@example.com",
            "Subject",
            "Body",
        )
