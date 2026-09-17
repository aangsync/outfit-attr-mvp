from io import BytesIO

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app, prepare_image
from app.schema import OutfitAnalysis


def test_analyze_forwards_user_hint_and_strips_metadata(monkeypatch) -> None:
    received: dict[str, str | None] = {}

    def fake_analyze_image(
        _image_bytes: bytes, content_type: str, hint: str | None = None
    ) -> OutfitAnalysis:
        received["content_type"] = content_type
        received["hint"] = hint
        return OutfitAnalysis(
            outfit_vibe="",
            palette=[],
            items=[],
        )

    image = BytesIO()
    Image.new("RGB", (1, 1)).save(image, format="PNG")
    monkeypatch.setattr("app.main.analyze_image", fake_analyze_image)

    response = TestClient(app).post(
        "/analyze",
        files={"file": ("outfit.png", image.getvalue(), "image/png")},
        data={"hint": "this is the bag I care about"},
    )

    assert response.status_code == 200
    assert "item_count" not in response.json()
    assert received == {
        "content_type": "image/png",
        "hint": "this is the bag I care about",
    }


def test_analyze_rejects_hint_over_1000_characters() -> None:
    image = BytesIO()
    Image.new("RGB", (1, 1)).save(image, format="PNG")

    response = TestClient(app).post(
        "/analyze",
        files={"file": ("outfit.png", image.getvalue(), "image/png")},
        data={"hint": "x" * 1001},
    )

    assert response.status_code == 422


def test_analyze_rejects_invalid_image() -> None:
    response = TestClient(app).post(
        "/analyze",
        files={"file": ("outfit.png", b"not an image", "image/png")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "File is not a valid image."


def test_analyze_returns_generic_provider_error(monkeypatch) -> None:
    def fake_analyze_image(*_args, **_kwargs) -> OutfitAnalysis:
        raise RuntimeError("sensitive provider detail")

    image = BytesIO()
    Image.new("RGB", (1, 1)).save(image, format="PNG")
    monkeypatch.setattr("app.main.analyze_image", fake_analyze_image)

    response = TestClient(app).post(
        "/analyze",
        files={"file": ("outfit.png", image.getvalue(), "image/png")},
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "Vision analysis failed. Try again later."


def test_prepare_image_strips_exif_metadata() -> None:
    source = BytesIO()
    exif = Image.Exif()
    exif[0x010F] = "Example camera"
    Image.new("RGB", (2, 2)).save(source, format="JPEG", exif=exif)

    clean_bytes, content_type = prepare_image(source.getvalue(), max_image_pixels=100)

    with Image.open(BytesIO(clean_bytes)) as clean_image:
        assert content_type == "image/jpeg"
        assert not clean_image.getexif()


def test_prepare_image_rejects_excessive_pixel_count() -> None:
    source = BytesIO()
    Image.new("RGB", (10, 10)).save(source, format="PNG")

    with pytest.raises(HTTPException, match="Image dimensions are too large"):
        prepare_image(source.getvalue(), max_image_pixels=99)