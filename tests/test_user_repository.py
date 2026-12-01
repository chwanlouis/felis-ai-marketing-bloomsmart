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
    assert "#is_active = :true" in reset_condition
    assert "#is_validated = :true" in reset_condition
    assert "#is_email_verified = :true" in reset_condition

    assert repository.store_email_verification_token("u1", "verify-hash", 500, 100)
    verification_call = resource.table.calls[-1]
    verification_condition = str(verification_call["ConditionExpression"])
    assert "attribute_exists(#user_id)" in verification_condition
    assert "#is_active" not in verification_condition
    assert "#is_validated" not in verification_condition
