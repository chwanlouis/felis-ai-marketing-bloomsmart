import re
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parents[1] / "bloomsmart"))

from models.user import UserModel
from repository.user import UserRepository


class FakeTable:
    def __init__(self):
        self.items = {}
        self.put_calls = 0

    def put_item(self, Item):
        self.put_calls += 1
        self.items[Item["user_id"]] = Item

    def get_item(self, Key):
        return {"Item": self.items.get(Key["user_id"])}

    def scan(self, **kwargs):
        return {"Items": list(self.items.values())}

    def update_item(self, **kwargs):
        values = kwargs["ExpressionAttributeValues"]
        names = kwargs["ExpressionAttributeNames"]
        key = kwargs["Key"]["user_id"]
        self.items[key].update({
            names[f"#{name.lstrip(':')}"]: value
            for name, value in values.items()
        })


class FakeResource:
    def __init__(self):
        self.fake_table = FakeTable()

    def Table(self, _name):
        return self.fake_table


def test_user_save_and_read_are_pydantic_models():
    resource = FakeResource()
    repository = UserRepository(dynamodb_resource=resource)
    user = UserModel(user_id="u1", username="demo", password_hash="hash")

    assert repository.save(user)
    loaded = repository.get_by_id("u1")

    assert isinstance(loaded, UserModel)
    assert loaded.user_id == "u1"


def test_invalid_user_is_rejected_before_dynamo_write():
    resource = FakeResource()
    repository = UserRepository(dynamodb_resource=resource)

    with pytest.raises(ValidationError):
        repository.save({"user_id": "u1", "username": "demo"})

    assert resource.fake_table.put_calls == 0


def test_update_revalidates_merged_user_before_write():
    resource = FakeResource()
    repository = UserRepository(dynamodb_resource=resource)
    repository.save(UserModel(user_id="u1", username="demo", password_hash="hash"))

    with pytest.raises(ValidationError):
        repository.update_google_credentials("u1", "", clear_password=True)


def test_new_registrations_require_admin_validation():
    repository = UserRepository(dynamodb_resource=FakeResource())
    user = repository.create_user(
        username="new-customer",
        phone_number="61234567",
        password="valid-password",
    )

    assert user is not None
    assert not user.is_validated
    assert repository.verify_identifier_password("new-customer", "valid-password") is None
    assert repository.update_validation_status(user.user_id, True)
    assert repository.verify_identifier_password("new-customer", "valid-password") is not None


def test_changing_customer_phone_requires_revalidation():
    repository = UserRepository(dynamodb_resource=FakeResource())
    user = repository.create_user(
        username="new-customer",
        phone_number="61234567",
        password="valid-password",
    )
    assert user is not None
    assert repository.update_validation_status(user.user_id, True)

    result = repository.update_phone_number(user.user_id, "69876543")

    assert result == "updated_revalidate"
    assert repository.get_user_by_id(user.user_id).is_validated is False


def test_updating_customer_contact_revalidates_phone_and_email() -> None:
    repository = UserRepository(dynamodb_resource=FakeResource())
    user = UserModel(
        user_id="contact-user",
        username="customer",
        email="old@example.com",
        phone_number="+85261234567",
        password_hash="hash",
        is_email_verified=True,
        is_validated=True,
        auth_version=3,
        email_verification_token_hash="old-verification-token",
        email_verification_expires_at=500,
        password_reset_token_hash="old-reset-token",
        password_reset_expires_at=500,
        password_reset_admin_issued=True,
    )
    assert repository.save(user)

    result = repository.update_customer_contact(
        user.user_id,
        " New@Example.com ",
        "69876543",
    )
    updated_user = repository.get_user_by_id(user.user_id)

    assert result == "updated_revalidate"
    assert updated_user.email == "new@example.com"
    assert updated_user.phone_number == "+85269876543"
    assert not updated_user.is_email_verified
    assert not updated_user.is_validated
    assert updated_user.auth_version == 4
    assert updated_user.email_verification_token_hash is None
    assert updated_user.password_reset_token_hash is None
    assert not updated_user.password_reset_admin_issued


def test_customer_contact_rejects_invalid_or_duplicate_email() -> None:
    repository = UserRepository(dynamodb_resource=FakeResource())
    user = UserModel(
        user_id="contact-user",
        username="customer",
        email="customer@example.com",
        phone_number="+85261234567",
        password_hash="hash",
    )
    other_user = UserModel(
        user_id="other-user",
        username="other",
        email="other@example.com",
        phone_number="+85269876543",
        password_hash="hash",
    )
    assert repository.save(user)
    assert repository.save(other_user)

    assert repository.update_customer_contact(
        user.user_id,
        "invalid-email",
        "61234567",
    ) == "invalid_email"
    assert repository.update_customer_contact(
        user.user_id,
        "OTHER@example.com",
        "61234567",
    ) == "duplicate_email"


def test_reset_and_verification_tokens_use_separate_eligibility_conditions() -> None:
    class CaptureTable:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def update_item(self, **kwargs: object) -> None:
            self.calls.append(kwargs)

    class CaptureResource:
        def __init__(self) -> None:
            self.table = CaptureTable()

        def Table(self, _name: str) -> CaptureTable:
            return self.table

    resource = CaptureResource()
    repository = UserRepository(dynamodb_resource=resource)

    assert repository.store_password_reset_token("u1", "reset-hash", 500, 100)
    reset_call = resource.table.calls[-1]
    reset_condition = str(reset_call["ConditionExpression"])
    reset_names = reset_call["ExpressionAttributeNames"]
    assert isinstance(reset_names, dict)
    assert "#is_active = :true" in reset_condition
    assert "#is_validated = :true" in reset_condition
    assert "#is_email_verified = :true" in reset_condition
    assert "#password_reset_requested_at" in reset_condition
    assert "#admin_issued = :admin_issued" in str(reset_call["UpdateExpression"])
    reset_values = reset_call["ExpressionAttributeValues"]
    assert isinstance(reset_values, dict)
    assert reset_values[":admin_issued"] is False
    assert all(
        alias in reset_names
        for alias in re.findall(r"#[A-Za-z0-9_]+", reset_condition)
    )

    assert repository.store_admin_password_reset_token(
        "u1",
        "admin-reset-hash",
        500,
        100,
    )
    admin_reset_call = resource.table.calls[-1]
    admin_reset_condition = str(admin_reset_call["ConditionExpression"])
    admin_reset_names = admin_reset_call["ExpressionAttributeNames"]
    assert "#is_active = :true" in admin_reset_condition
    assert "#is_validated = :true" in admin_reset_condition
    assert "#is_email_verified" not in admin_reset_condition
    assert admin_reset_names["#admin_issued"] == "password_reset_admin_issued"
    admin_reset_values = admin_reset_call["ExpressionAttributeValues"]
    assert isinstance(admin_reset_values, dict)
    assert admin_reset_values[":admin_issued"] is True
    assert all(
        alias in admin_reset_names
        for alias in re.findall(r"#[A-Za-z0-9_]+", admin_reset_condition)
    )

    assert repository.consume_password_reset_token(
        "u1",
        "admin-reset-hash",
        200,
        "new-password-hash",
    )
    consume_call = resource.table.calls[-1]
    consume_condition = str(consume_call["ConditionExpression"])
    assert "(#is_email_verified = :true OR #admin_issued = :true)" in consume_condition
    assert "REMOVE #token_hash, #expires_at, #admin_issued" in str(
        consume_call["UpdateExpression"]
    )

    assert repository.store_email_verification_token("u1", "verify-hash", 500, 100)
    verification_call = resource.table.calls[-1]
    verification_condition = str(verification_call["ConditionExpression"])
    verification_names = verification_call["ExpressionAttributeNames"]
    assert isinstance(verification_names, dict)
    assert "attribute_exists(#user_id)" in verification_condition
    assert "#is_active" not in verification_condition
    assert "#is_validated" not in verification_condition
    assert "#email_verification_requested_at" in verification_condition
    assert all(
        alias in verification_names
        for alias in re.findall(r"#[A-Za-z0-9_]+", verification_condition)
    )
