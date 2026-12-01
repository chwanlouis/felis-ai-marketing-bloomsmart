import json
import time
import uuid
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from models.product import ProductType, parse_product_types
from repository.product import product_repository
from services.product_pdf import build_product_catalog_pdf
from tools.env_handler import environment_handler
from tools.logger import get_logger
from tools.s3_client import s3_client


logger = get_logger(__name__)
JOB_PREFIX = "product-pdf-jobs"
DOWNLOAD_URL_TTL_SECONDS = 300
JOB_STALE_SECONDS = 7200
PRODUCT_TYPE_VALUES = {product_type.value for product_type in ProductType}
sqs_client = boto3.client("sqs", region_name=environment_handler.AWS_REGION)


def _bucket_name() -> str:
    bucket_name = environment_handler.S3_BUCKET_NAME
    if not bucket_name:
        raise RuntimeError("S3_BUCKET_NAME is not configured")
    return bucket_name


def _job_status_key(job_id: str) -> str:
    return f"{JOB_PREFIX}/{job_id}/status.json"


def _job_pdf_key(job_id: str) -> str:
    return f"{JOB_PREFIX}/{job_id}/product-catalog.pdf"


def _write_job_record(job_id: str, record: dict[str, Any]) -> None:
    try:
        s3_client.put_object(
            Bucket=_bucket_name(),
            Key=_job_status_key(job_id),
            Body=json.dumps(
                {**record, "updated_at": int(time.time())},
                ensure_ascii=False,
            ).encode("utf-8"),
            ContentType="application/json",
            CacheControl="no-store",
        )
    except (BotoCoreError, ClientError) as exc:
        logger.exception("Unable to persist product PDF job: job_id=%s", job_id)
        raise RuntimeError("Unable to persist product PDF job") from exc


def _read_job_record(job_id: str) -> dict[str, Any] | None:
    try:
        response = s3_client.get_object(
            Bucket=_bucket_name(),
            Key=_job_status_key(job_id),
        )
        record = json.loads(response["Body"].read())
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {
            "NoSuchKey",
            "404",
            "NotFound",
        }:
            return None
        logger.exception("Unable to read product PDF job: job_id=%s", job_id)
        raise RuntimeError("Unable to read product PDF job") from exc
    except (BotoCoreError, OSError, TypeError, ValueError) as exc:
        logger.exception("Unable to read product PDF job: job_id=%s", job_id)
        raise RuntimeError("Unable to read product PDF job") from exc

    if not isinstance(record, dict):
        raise RuntimeError("Product PDF job record is invalid")
    return record


def get_export_products(product_type: str) -> list[dict[str, Any]]:
    return [
        product
        for product in product_repository.list_products()
        if product.get("is_suspend") is not True
        and (
            product_type == "all"
            or product_type in parse_product_types(product.get("product_type", ""))
        )
    ]


def submit_product_pdf_job(product_type: str, requested_by: str) -> str:
    queue_url = environment_handler.PRODUCT_PDF_QUEUE_URL.strip()
    if not queue_url:
        raise RuntimeError("PRODUCT_PDF_QUEUE_URL is not configured")
    if product_type != "all" and product_type not in PRODUCT_TYPE_VALUES:
        raise ValueError("Product type not found")

    job_id = uuid.uuid4().hex
    job_record: dict[str, Any] = {
        "job_id": job_id,
        "requested_by": requested_by,
        "product_type": product_type,
        "status": "queued",
    }
    _write_job_record(job_id, job_record)
    try:
        sqs_client.send_message(
            QueueUrl=queue_url,
            MessageBody=json.dumps(
                {
                    "job_id": job_id,
                    "product_type": product_type,
                    "requested_by": requested_by,
                }
            ),
        )
    except (BotoCoreError, ClientError) as exc:
        logger.exception("Unable to enqueue product PDF job: job_id=%s", job_id)
        job_record.update({
            "status": "failed",
            "error": "Unable to start PDF generation. Please try again.",
        })
        _write_job_record(job_id, job_record)
        raise RuntimeError("Unable to enqueue product PDF job") from exc
    return job_id


def get_product_pdf_job_status(
    job_id: str,
    requested_by: str,
) -> dict[str, str] | None:
    try:
        normalized_job_id = uuid.UUID(job_id).hex
    except ValueError:
        return None

    record = _read_job_record(normalized_job_id)
    if not record or record.get("requested_by") != requested_by:
        return None

    response = {
        "job_id": normalized_job_id,
        "status": str(record.get("status", "failed")),
    }
    if (
        response["status"] in {"queued", "processing"}
        and int(record.get("updated_at", 0)) > 0
        and int(time.time()) - int(record["updated_at"]) > JOB_STALE_SECONDS
    ):
        return {
            "job_id": normalized_job_id,
            "status": "failed",
            "error": "PDF generation timed out. Please try again.",
        }
    if response["status"] == "completed":
        try:
            response["download_url"] = s3_client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": _bucket_name(),
                    "Key": _job_pdf_key(normalized_job_id),
                    "ResponseContentType": "application/pdf",
                    "ResponseContentDisposition": (
                        'attachment; filename="product-catalog.pdf"'
                    ),
                },
                ExpiresIn=DOWNLOAD_URL_TTL_SECONDS,
            )
        except (BotoCoreError, ClientError) as exc:
            logger.exception(
                "Unable to create product PDF download URL: job_id=%s",
                normalized_job_id,
            )
            raise RuntimeError("Unable to create product PDF download URL") from exc
    if record.get("error"):
        response["error"] = str(record["error"])
    return response


def process_product_pdf_job(
    job_id: str,
    product_type: str,
    requested_by: str,
) -> None:
    normalized_job_id = uuid.UUID(job_id).hex
    job_record = _read_job_record(normalized_job_id)
    if not job_record or job_record.get("requested_by") != requested_by:
        raise RuntimeError("Product PDF job record is missing or invalid")
    if job_record.get("status") == "completed":
        return

    job_record.update({"status": "processing"})
    job_record.pop("error", None)
    _write_job_record(normalized_job_id, job_record)

    try:
        if product_type != "all" and product_type not in PRODUCT_TYPE_VALUES:
            raise ValueError("Product type not found")
        pdf_content = build_product_catalog_pdf(
            get_export_products(product_type),
            product_type,
        )
        s3_client.put_object(
            Bucket=_bucket_name(),
            Key=_job_pdf_key(normalized_job_id),
            Body=pdf_content,
            ContentType="application/pdf",
            ContentDisposition='attachment; filename="product-catalog.pdf"',
            CacheControl="no-store",
        )
    except Exception:
        logger.exception("Product PDF generation failed: job_id=%s", normalized_job_id)
        job_record.update({
            "status": "failed",
            "error": "PDF generation failed. Please try again.",
        })
        _write_job_record(normalized_job_id, job_record)
        return

    job_record.update({
        "status": "completed",
        "download_key": _job_pdf_key(normalized_job_id),
    })
    _write_job_record(normalized_job_id, job_record)


def handle_product_pdf_sqs_event(event: dict[str, Any]) -> dict[str, list[dict[str, str]]]:
    records = event.get("Records")
    if not isinstance(records, list):
        raise ValueError("SQS event must contain Records")

    batch_item_failures: list[dict[str, str]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("SQS record is invalid")
        message_id = str(record.get("messageId", ""))
        try:
            payload = json.loads(str(record.get("body", "")))
            if not isinstance(payload, dict):
                raise ValueError("Product PDF message is invalid")
            process_product_pdf_job(
                str(payload["job_id"]),
                str(payload["product_type"]),
                str(payload["requested_by"]),
            )
        except (KeyError, TypeError, ValueError, RuntimeError):
            logger.exception("Unable to process product PDF queue message")
            if not message_id:
                raise ValueError("SQS record is missing messageId")
            batch_item_failures.append({"itemIdentifier": message_id})
    return {"batchItemFailures": batch_item_failures}
