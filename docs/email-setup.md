# Email delivery setup

The application sends password-reset and email-verification messages through
Amazon SES v2. It also emails an invoice PDF when an administrator confirms an
order. Reset links are issued only to active, admin-validated users with a
verified email address; invoices are sent only to customers with a verified
email address. An administrator can retry invoice delivery from the order
management page.

Configure these values in the Lambda environment:

| Variable | Required value |
| --- | --- |
| `AWS_REGION` | SES region used by the application |
| `EMAIL_FROM_ADDRESS` | Sender address or domain verified in SES in that region |
| `PUBLIC_BASE_URL` | Canonical HTTPS origin of the application, without a trailing slash |

For local development, set the same values in `bloomsmart/.env`. The
application requires a canonical HTTPS `PUBLIC_BASE_URL` before issuing links;
it does not build email links from incoming Host headers.

Grant the Lambda execution role permission to send from the verified identity,
scoped to its SES identity ARN:

```json
{
  "Effect": "Allow",
  "Action": "ses:SendEmail",
  "Resource": "arn:aws:ses:REGION:ACCOUNT_ID:identity/verified.example.com"
}
```

If the SES account is in its sandbox, verify recipient addresses or request
production access before testing delivery. These Lambda settings and IAM
permissions must be provisioned separately from deployments that only update
the function code.

Password-reset links expire after 30 minutes. Email-verification links expire
after 24 hours. Both flows limit issuance to one request per user per 60 seconds.
