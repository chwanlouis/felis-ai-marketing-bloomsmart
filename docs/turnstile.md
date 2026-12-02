# Cloudflare Turnstile

The login, forgot-password, and email-verification resend forms use Cloudflare Turnstile. The application verifies every submitted token server-side before checking credentials or looking up an account. The email login API (`POST /login/email`) also requires a `captcha_token` in its JSON body. Email ownership confirmation via the one-time link does not require CAPTCHA.

Configure these values in the deployed application environment or secret store:

- `TURNSTILE_SITE_KEY`: public site key used by the browser widgets.
- `TURNSTILE_SECRET_KEY`: private secret used only for server-side Siteverify requests. Store it in AWS Secrets Manager or another deployment secret store; never commit it.
- `PUBLIC_BASE_URL`: the public origin for this deployment. The hostname must match the hostname returned by Turnstile.

Configure the Turnstile widget for the deployment hostname. With production keys, the backend checks the returned action (`login` or `password_reset`) and hostname. Cloudflare's documented always-pass test secret returns `example.com` without an action, so the verifier handles that specific test response separately. Local and automated tests should use Cloudflare's test keys or mock the verifier; do not use production secrets in tests.

Turnstile reduces automated abuse but does not stop volumetric or application-layer DDoS. AWS WAF/API Gateway rate-based rules should be configured separately for `/login`, `/login/email`, `/forgot-password`, and `/email-verification`.
