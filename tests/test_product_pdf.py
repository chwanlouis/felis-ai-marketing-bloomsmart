import pytest

from services import product_pdf


def test_prefetch_product_images_deduplicates_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fetched_urls: list[str] = []

    def fetch_image(photo_url: str) -> bytes:
        fetched_urls.append(photo_url)
        return photo_url.encode("utf-8")

    monkeypatch.setattr(product_pdf, "_fetch_product_image_data", fetch_image)

    image_data = product_pdf._prefetch_product_images(
        [
            {"photo_url": "https://images.example.com/one.jpg|unused.jpg"},
            {"photo_url": "https://images.example.com/one.jpg"},
            {"photo_url": "https://images.example.com/two.jpg"},
            {"photo_url": ""},
        ]
    )

    expected_urls = {
        "https://images.example.com/one.jpg",
        "https://images.example.com/two.jpg",
    }
    assert set(fetched_urls) == expected_urls
    assert image_data == {
        photo_url: photo_url.encode("utf-8")
        for photo_url in expected_urls
    }


def test_build_product_pdf_handles_unavailable_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        product_pdf,
        "_fetch_product_image_data",
        lambda _photo_url: None,
    )

    pdf_content = product_pdf.build_product_catalog_pdf(
        [
            {
                "cn_name": "測試產品",
                "en_name": "Test product",
                "price": "10.00",
                "unit": "kg",
                "photo_url": "https://images.example.com/missing.jpg",
            }
        ],
        "all",
    )

    assert pdf_content.startswith(b"%PDF-")
