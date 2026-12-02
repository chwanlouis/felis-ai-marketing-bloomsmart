import os


class EnvironmentHandler:
    def __init__(self) -> None:
        self.DYNAMODB_TABLE_PRODUCT = os.getenv("DYNAMODB_TABLE_PRODUCT", None)
        self.DYNAMODB_TABLE_USER = os.getenv("DYNAMODB_TABLE_USER", None)
        self.DYNAMODB_TABLE_SESSION = os.getenv("DYNAMODB_TABLE_SESSION", None)
        self.DYNAMODB_TABLE_ORDER = os.getenv("DYNAMODB_TABLE_ORDER", None)
        self.AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
        self.S3_BUCKET_NAME = os.environ.get(
            "S3_BUCKET_NAME",
            os.environ.get("AWS_S3_BUCKET_NAME"),
        )
        self.GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
        self.PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "")
        self.TURNSTILE_SITE_KEY = os.getenv("TURNSTILE_SITE_KEY", "")
        self.TURNSTILE_SECRET_KEY = os.getenv("TURNSTILE_SECRET_KEY", "")
        self.BREVO_API_KEY = os.getenv("BREVO_API_KEY", "")
        self.BREVO_SMTP_KEY = os.getenv("BREVO_SMTP_KEY", "")
        self.BREVO_SENDER_EMAIL = os.getenv("BREVO_SENDER_EMAIL", "")
        self.BREVO_SENDER_NAME = os.getenv("BREVO_SENDER_NAME", "BloomSmart")
        self.PRODUCT_PDF_QUEUE_URL = os.getenv("PRODUCT_PDF_QUEUE_URL", "")


environment_handler = EnvironmentHandler()
