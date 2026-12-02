# Product PDF export jobs

Product catalog exports are queued to SQS so the browser request does not wait
for image downloads and PDF rendering. The existing Lambda handles both the
authenticated API request and SQS worker events. Job status and generated PDFs
are stored under the `product-pdf-jobs/` prefix in the configured S3 bucket;
completed jobs are downloaded through a short-lived signed URL.

The UAT deployment workflow creates the standard queue and dead-letter queue,
configures the Lambda queue URL and SQS event source mapping, and sets the
Lambda timeout to 300 seconds. The SQS visibility timeout is 1,800 seconds.
The deployment credentials need permission to create/configure SQS queues,
manage the Lambda event source mapping and environment, and add an inline
policy to the Lambda execution role.

The Lambda execution role needs `sqs:GetQueueUrl`, `sqs:SendMessage`,
`sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:GetQueueAttributes`, and
`sqs:ChangeMessageVisibility` on the product PDF queue. It also needs
`s3:GetObject` and `s3:PutObject` on
`arn:aws:s3:::<configured-bucket>/product-pdf-jobs/*`.

Configure an S3 lifecycle rule for the `product-pdf-jobs/` prefix to expire
objects after one day. Invoice PDFs shared by WhatsApp are stored under
`invoice-downloads/`; their presigned download links expire after one hour.
Configure the same one-day S3 lifecycle expiration for this prefix so generated
invoice files are removed after the links expire. When deploying outside the
UAT workflow, provision the same queue, dead-letter queue, event source mapping,
Lambda settings, and permissions, and set `PRODUCT_PDF_QUEUE_URL`.
