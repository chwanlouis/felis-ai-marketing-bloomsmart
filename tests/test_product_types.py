import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "bloomsmart"))

from models.product import ProductModel, ProductType, parse_product_types


def test_seasoning_type_is_normalized_and_preserved():
    product = ProductModel.model_validate({
        "product_id": "seasoning-1",
        "product_type": "調味料",
    })

    assert product.product_type == [ProductType.SEASONING]
    assert parse_product_types("調味料|海產類") == ["調味料", "海產類"]


def test_legacy_product_type_labels_remain_supported():
    assert parse_product_types("熱賣產品|期間限定") == [
        ProductType.HOT_SELLING.value,
        ProductType.LIMITED_TIME.value,
    ]
