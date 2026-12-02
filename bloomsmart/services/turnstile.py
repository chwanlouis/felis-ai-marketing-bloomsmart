import json
import http.client
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlsplit

from guiderail.service import ServiceBaseClass
from tools.env_handler import environment_handler


TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TURNSTILE_TIMEOUT_SECONDS = 5
TURNSTILE_ALWAYS_PASS_TEST_SECRET = "1x0000000000000000000000000000000AA"


class TurnstileVerificationError(RuntimeError):
    pass


class TurnstileService(ServiceBaseClass):
    def verify_token(self, token: str, expected_action: str) -> bool:
        secret_key = environment_handler.TURNSTILE_SECRET_KEY.strip()
        site_key = environment_handler.TURNSTILE_SITE_KEY.strip()
        try:
            expected_hostname = urlsplit(
                environment_handler.PUBLIC_BASE_URL
            ).hostname
        except ValueError as exc:
            raise TurnstileVerificationError(
                "Turnstile verification is not configured"
            ) from exc
        if not secret_key or not site_key or not expected_hostname:
            raise TurnstileVerificationError(
                "Turnstile verification is not configured"
            )
        if not token.strip():
            return False

        payload = urllib.parse.urlencode(
            {
                "secret": secret_key,
                "response": token.strip(),
            }
        ).encode("ascii")
        request = urllib.request.Request(
            TURNSTILE_VERIFY_URL,
            data=payload,
            headers={
                "accept": "application/json",
                "content-type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request,
                timeout=TURNSTILE_TIMEOUT_SECONDS,
            ) as response:
                verification = json.loads(response.read().decode("utf-8"))
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            TimeoutError,
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as exc:
            raise TurnstileVerificationError(
                "Turnstile verification could not be completed"
            ) from exc

        if not isinstance(verification, dict):
            raise TurnstileVerificationError(
                "Turnstile returned an invalid response"
            )
        if secret_key == TURNSTILE_ALWAYS_PASS_TEST_SECRET:
            return (
                verification.get("success") is True
                and verification.get("hostname") == "example.com"
                and "action" not in verification
            )
        return (
            verification.get("success") is True
            and verification.get("action") == expected_action
            and isinstance(verification.get("hostname"), str)
            and verification["hostname"].lower() == expected_hostname.lower()
        )


turnstile_service = TurnstileService()
