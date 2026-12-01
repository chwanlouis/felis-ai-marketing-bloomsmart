# Transactional email setup

The application sends password-reset and email-verification messages through
Brevo's transactional email API. It also emails an invoice PDF when an
administrator confirms an order. Reset links are issued only to active,
admin-validated users with a verified email address; invoices are sent only to
customers with a verified email address. An administrator can retry invoice
delivery from the order management page.

Configure these values in the Lambda environment and in `bloomsmart/.env` for
local development:

| Variable | Required value |
| --- | --- |
| `BREVO_API_KEY` | Brevo REST API key |
| `BREVO_SENDER_EMAIL` | Sender address verified/authenticated in Brevo |
| `BREVO_SENDER_NAME` | Optional display name; defaults to `BloomSmart` |
| `PUBLIC_BASE_URL` | Canonical application origin, without a trailing slash |

Authenticate the sending domain and configure the sender address in Brevo.
The application permits
`http://localhost`, `http://127.0.0.1`, or `http://[::1]` for local links; other
origins must use HTTPS. It does not construct links from incoming Host headers.

Create the API key in Brevo's API keys settings, not the SMTP keys settings.
Provision the Lambda environment values separately from deployments that only
update the function code.

Password-reset links expire after 30 minutes. Email-verification links expire
after 24 hours. Both flows limit issuance to one request per user per 60 seconds.
