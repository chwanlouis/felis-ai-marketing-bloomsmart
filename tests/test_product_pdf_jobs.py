import json
from io import BytesIO
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

import routes.products as products_routes
from lambda_function import app
from models.user import UserModel, UserRole
from services import product_pdf_jobs
from tools.permissions import get_current_user


def test_submit_product_pdf_job_persists_and_enqueues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored_objects: list[dict[str, object]] = []
    sent_messages: list[dict[str, object]] = []
    monkeypatch.setattr(
        product_pdf_jobs.environment_handler,
        "S3_BUCKET_NAME",
        "test-bucket",
    )
    monkeypatch.setattr(
        product_pdf_jobs.environment_handler,
        "PRODUCT_PDF_QUEUE_URL",
        "https://sqs.example/queue",
    )
    monkeypatch.setattr(
        product_pdf_jobs.s3_client,
        "put_object",
        lambda **kwargs: stored_objects.append(kwargs),
    )
    monkeypatch.setattr(
        product_pdf_jobs.sqs_client,
        "send_message",
        lambda **kwargs: sent_messages.append(kwargs),
    )

    job_id = product_pdf_jobs.submit_product_pdf_job("all", "admin-user")

    assert len(job_id) == 32
    stored_record = json.loads(stored_objects[0]["Body"])
    assert {
        key: stored_record[key]
        for key in ("job_id", "requested_by", "product_type", "status")
    } == {
        "job_id": job_id,
        "requested_by": "admin-user",
        "product_type": "all",
        "status": "queued",
    }
    assert isinstance(stored_record["updated_at"], int)
    assert json.loads(sent_messages[0]["MessageBody"]) == {
        "job_id": job_id,
        "product_type": "all",
        "requested_by": "admin-user",
    }


def test_product_pdf_job_completion_uploads_pdf_and_marks_completed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written_records: list[dict[str, object]] = []
    uploaded_objects: list[dict[str, object]] = []
    monkeypatch.setattr(
        product_pdf_jobs,
        "_read_job_record",
        lambda _job_id: {
            "job_id": "f" * 32,
            "requested_by": "admin-user",
            "product_type": "all",
            "status": "queued",
        },
    )
    monkeypatch.setattr(
        product_pdf_jobs,
        "_write_job_record",
        lambda _job_id, record: written_records.append(dict(record)),
    )
    monkeypatch.setattr(
        product_pdf_jobs,
        "get_export_products",
        lambda _product_type: [{"id": "p1"}],
    )
    monkeypatch.setattr(
        product_pdf_jobs,
        "build_product_catalog_pdf",
        lambda _products, _product_type: b"%PDF-test",
    )
    monkeypatch.setattr(
        product_pdf_jobs.environment_handler,
        "S3_BUCKET_NAME",
        "test-bucket",
    )
    monkeypatch.setattr(
        product_pdf_jobs.s3_client,
        "put_object",
        lambda **kwargs: uploaded_objects.append(kwargs),
    )

    product_pdf_jobs.process_product_pdf_job("f" * 32, "all", "admin-user")

    assert written_records[0]["status"] == "processing"
    assert written_records[-1]["status"] == "completed"
    assert uploaded_objects[0]["Body"] == b"%PDF-test"
    assert uploaded_objects[0]["ContentType"] == "application/pdf"


def test_get_completed_job_status_checks_owner_and_returns_signed_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        product_pdf_jobs.environment_handler,
        "S3_BUCKET_NAME",
        "test-bucket",
    )
    monkeypatch.setattr(
        product_pdf_jobs.s3_client,
        "get_object",
        lambda **_kwargs: {
            "Body": BytesIO(
                json.dumps(
                    {
                        "job_id": "f" * 32,
                        "requested_by": "admin-user",
                        "status": "completed",
                    }
                ).encode("utf-8")
            )
        },
    )
    monkeypatch.setattr(
        product_pdf_jobs.s3_client,
        "generate_presigned_url",
        lambda *_args, **_kwargs: "https://download.example/catalog.pdf",
    )
    job_id = "f" * 32

    status = product_pdf_jobs.get_product_pdf_job_status(job_id, "admin-user")
    unauthorized_status = product_pdf_jobs.get_product_pdf_job_status(
        job_id,
        "another-user",
    )

    assert status is not None
    assert status["status"] == "completed"
    assert urlsplit(status["download_url"]).netloc == "download.example"
    assert unauthorized_status is None


def test_product_pdf_job_routes_submit_and_report_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = UserModel(
        user_id="admin-user",
        username="admin",
        password_hash="admin-hash",
        role=UserRole.ADMIN,
    )
    submitted: list[tuple[str, str]] = []
    monkeypatch.setattr(
        products_routes,
        "submit_product_pdf_job",
        lambda product_type, requested_by: (
            submitted.append((product_type, requested_by)) or "f" * 32
        ),
    )
    monkeypatch.setattr(
        products_routes,
        "get_product_pdf_job_status",
        lambda job_id, requested_by: {
            "job_id": job_id,
            "status": "completed",
            "download_url": "https://download.example/catalog.pdf",
        },
    )
    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        with TestClient(app) as client:
            submission = client.post("/product/export-jobs/all")
            job_status = client.get(
                f"/product/export-jobs/status/{'f' * 32}",
            )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert submission.status_code == 202
    assert submission.json() == {"job_id": "f" * 32, "status": "queued"}
    assert submitted == [("all", admin.user_id)]
    assert job_status.status_code == 200
    assert job_status.json()["status"] == "completed"
