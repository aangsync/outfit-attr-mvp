import json
from datetime import UTC, datetime
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.schema import ClothingItem
from app.search import (
    Product,
    SearchRequest,
    SearchResponse,
    build_queries,
    filter_and_rank_products,
    normalize_and_bucket,
    search_item,
    search_lens,
    search_shopping,
)


class FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code
        self.is_error = status_code >= 400

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict:
        return self.payload


def track_pants() -> ClothingItem:
    return ClothingItem(
        category="bottom",
        subcategory="track pants",
        color_primary="red",
        color_secondary=["white"],
        pattern="side stripe",
        material_guess="polyester",
        fit="relaxed",
        visible_details=["white side stripes", "adidas logo"],
        style_tags=["sporty", "streetwear"],
        brand_guess="adidas",
        search_query="red adidas track pants white stripes",
        confidence=0.95,
    )


def configure_search(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("SERPAPI_API_KEY", "test-key")
    monkeypatch.setattr("app.search.CACHE_PATH", tmp_path / "serpapi.json")


def test_build_queries_routes_brand_and_hint_without_default_price() -> None:
    queries = build_queries(track_pants(), "cheap dupe")

    assert "adidas" in queries.best_fit
    assert queries.best_fit == track_pants().search_query
    assert "adidas" in queries.similar
    assert "cheap dupe" in queries.similar
    assert "under" not in queries.similar
    assert "cheap dupe" not in queries.related


def test_build_queries_appends_an_explicit_price_filter() -> None:
    queries = build_queries(track_pants(), max_price=40)

    assert "under 40 USD" in queries.similar


def test_normalize_skips_invalid_google_urls_and_duplicates() -> None:
    results = normalize_and_bucket(
        [
            {"title": "Red pants", "link": "https://shop.test/pants", "extracted_price": 29.0},
            {"title": "Duplicate", "link": "https://shop.test/pants"},
            {"title": "Query page", "link": "https://www.google.com/search?q=pants"},
            {"title": "Google product", "product_id": "12345"},
            {"title": "Missing URL"},
        ],
        "similar",
    )

    assert len(results) == 2
    assert results[0].url == "https://shop.test/pants"
    assert results[0].price == 29.0
    assert results[1].url == "https://www.google.com/shopping/product/12345?gl=us"
    assert all("google.com/search" not in result.url for result in results)


def test_relevance_filter_drops_jeans_from_belt_results() -> None:
    belt = track_pants().model_copy(
        update={
            "category": "accessory",
            "subcategory": "belt",
            "search_query": "black leather belt gold buckle",
        }
    )
    products = [
        Product(title="Blue high rise jeans", url="https://shop.test/jeans", bucket="best_fit"),
        Product(title="Black leather belt gold buckle", url="https://shop.test/belt", bucket="best_fit"),
    ]

    filtered = filter_and_rank_products(products, belt, belt.search_query)

    assert [product.title for product in filtered] == ["Black leather belt gold buckle"]


def test_relevance_filter_keeps_product_titles_without_a_category_noun() -> None:
    products = [
        Product(
            title="Adidas Firebird Classics in Red",
            url="https://shop.test/firebird",
            bucket="similar",
        )
    ]

    filtered = filter_and_rank_products(products, track_pants(), "red track pants")

    assert filtered == products


def test_no_results_response_becomes_empty_payload(monkeypatch, tmp_path) -> None:
    configure_search(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "app.search.httpx.get",
        lambda *_args, **_kwargs: FakeResponse(
            {"error": "Google hasn't returned any results for this query."},
            status_code=400,
        ),
    )

    assert search_shopping("rare belt query") == []


def test_shopping_parses_both_result_lists_and_caches(monkeypatch, tmp_path) -> None:
    configure_search(monkeypatch, tmp_path)
    calls: list[dict] = []

    def fake_get(_url, params, timeout):
        calls.append(params)
        return FakeResponse(
            {
                "shopping_results": [
                    {
                        "title": "Red track pants",
                        "product_link": "https://store.test/red-pants",
                        "thumbnail": "https://images.test/red.jpg",
                        "extracted_price": 32.5,
                        "source": "Example Store",
                    }
                ],
                "inline_shopping_results": [
                    {
                        "title": "Striped pants",
                        "link": "https://other.test/pants",
                        "extracted_price": 20,
                        "source": "Other Store",
                    }
                ],
            }
        )

    monkeypatch.setattr("app.search.httpx.get", fake_get)

    first = search_shopping("red track pants", max_price=40)
    second = search_shopping("red track pants", max_price=40)

    assert len(calls) == 1
    assert calls[0]["engine"] == "google_shopping"
    assert calls[0]["max_price"] == 40
    assert isinstance(calls[0]["max_price"], int)
    assert [product.merchant for product in first] == ["Example Store", "Other Store"]
    assert second == first


def test_lens_public_url_skips_upload_and_filters_visual_matches(monkeypatch, tmp_path) -> None:
    configure_search(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "app.search.httpx.post",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected upload")),
    )

    def fake_get(_url, params, timeout):
        assert params["engine"] == "google_lens"
        assert params["url"] == "https://images.test/outfit.jpg"
        assert params["q"] == "red track pants"
        return FakeResponse(
            {
                "visual_matches": [
                    {"title": "Track pants", "link": "https://amazon.com/pants", "source": "Amazon"},
                    {"title": "Mood board", "link": "https://pinterest.com/pin/1"},
                    {"title": "Priced product", "link": "https://store.test/pants", "price": {"extracted_value": 45}},
                ]
            }
        )

    monkeypatch.setattr("app.search.httpx.get", fake_get)

    products = search_lens(
        image_url="https://images.test/outfit.jpg",
        query="red track pants",
    )

    assert [product.title for product in products] == ["Track pants", "Priced product"]


def test_lens_uploads_compressed_bytes_then_searches(monkeypatch, tmp_path) -> None:
    configure_search(monkeypatch, tmp_path)
    live_calls: list[str] = []

    def fake_post(_url, data, files, timeout):
        live_calls.append("upload")
        assert data["api_key"] == "test-key"
        assert len(files["image"][1]) < 500_000
        return FakeResponse({"image_id": "image-123"})

    def fake_get(_url, params, timeout):
        live_calls.append("lens")
        assert params["image_id"] == "image-123"
        return FakeResponse({"products": []})

    image = BytesIO()
    Image.new("RGB", (100, 100), "red").save(image, format="PNG")
    monkeypatch.setattr("app.search.httpx.post", fake_post)
    monkeypatch.setattr("app.search.httpx.get", fake_get)

    assert search_lens(image_bytes=image.getvalue()) == []
    assert live_calls == ["upload", "lens"]


def test_best_fit_falls_back_to_one_shopping_call(monkeypatch, tmp_path) -> None:
    configure_search(monkeypatch, tmp_path)
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr("app.search.search_lens", lambda **_kwargs: [])

    def fake_shopping(query, **kwargs):
        calls.append((query, kwargs["bucket"]))
        return []

    monkeypatch.setattr("app.search.search_shopping", fake_shopping)
    request = SearchRequest(
        item=track_pants(),
        bucket="best_fit",
        image_url="https://images.test/outfit.jpg",
    )

    response = search_item(request)

    assert response.engine_used == "google_shopping_fallback"
    assert calls == [(response.query_used, "best_fit")]


def test_best_fit_passes_image_and_query_to_lens(monkeypatch, tmp_path) -> None:
    configure_search(monkeypatch, tmp_path)
    calls: list[dict] = []

    def fake_lens(**kwargs):
        calls.append(kwargs)
        return []

    monkeypatch.setattr("app.search.search_lens", fake_lens)
    monkeypatch.setattr("app.search.search_shopping", lambda *_args, **_kwargs: [])

    response = search_item(
        SearchRequest(
            item=track_pants(),
            bucket="best_fit",
            image_url="https://images.test/outfit.jpg",
        )
    )

    assert calls == [
        {
            "image_bytes": None,
            "image_url": "https://images.test/outfit.jpg",
            "query": response.query_used,
        }
    ]


def test_similar_and_related_use_query_only_shopping(monkeypatch, tmp_path) -> None:
    configure_search(monkeypatch, tmp_path)
    calls: list[tuple[str, dict]] = []

    def fake_shopping(query, **kwargs):
        calls.append((query, kwargs))
        return [
            Product(
                title="Red Adidas track pants",
                url="https://shop.test/track-pants",
                bucket=kwargs["bucket"],
            )
        ]

    monkeypatch.setattr("app.search.search_shopping", fake_shopping)

    similar = search_item(SearchRequest(item=track_pants(), bucket="similar"))
    related = search_item(SearchRequest(item=track_pants(), bucket="related"))

    assert calls == [
        (similar.query_used, {"max_price": None, "bucket": "similar"}),
        (related.query_used, {"bucket": "related"}),
    ]


def test_similar_retries_a_broader_query_when_detailed_query_is_empty(
    monkeypatch, tmp_path
) -> None:
    configure_search(monkeypatch, tmp_path)
    calls: list[str] = []

    def fake_shopping(query, **kwargs):
        calls.append(query)
        if len(calls) == 1:
            return []
        return [
            Product(
                title="Adidas Firebird Track Pants",
                url="https://shop.test/firebird",
                bucket=kwargs["bucket"],
            )
        ]

    monkeypatch.setattr("app.search.search_shopping", fake_shopping)

    response = search_item(SearchRequest(item=track_pants(), bucket="similar"))

    assert calls == [
        "red adidas track pants white stripes",
        "red adidas track pants fashion",
    ]
    assert response.query_used == calls[1]
    assert [product.title for product in response.results] == [
        "Adidas Firebird Track Pants"
    ]


def test_best_fit_falls_back_when_lens_results_are_wrong_category(
    monkeypatch, tmp_path
) -> None:
    configure_search(monkeypatch, tmp_path)
    belt = track_pants().model_copy(
        update={
            "category": "accessory",
            "subcategory": "belt",
            "search_query": "black leather belt gold buckle",
        }
    )
    monkeypatch.setattr(
        "app.search.search_lens",
        lambda **_kwargs: [
            Product(
                title="Blue wide leg jeans",
                url="https://shop.test/jeans",
                bucket="best_fit",
            )
        ],
    )
    monkeypatch.setattr(
        "app.search.search_shopping",
        lambda query, **_kwargs: [
            Product(
                title="Black leather belt gold buckle",
                url="https://shop.test/belt",
                bucket="best_fit",
            )
        ],
    )

    response = search_item(
        SearchRequest(
            item=belt,
            bucket="best_fit",
            image_url="https://images.test/outfit.jpg",
        )
    )

    assert response.engine_used == "google_shopping_fallback"
    assert [product.title for product in response.results] == [
        "Black leather belt gold buckle"
    ]


def test_missing_key_returns_503(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("SERPAPI_API_KEY", "")
    monkeypatch.setattr("app.search.CACHE_PATH", tmp_path / "serpapi.json")

    response = TestClient(app).post(
        "/search",
        json={"item": track_pants().model_dump(), "bucket": "similar"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Missing SERPAPI_API_KEY."


def test_legacy_bucket_names_are_rejected() -> None:
    response = TestClient(app).post(
        "/search",
        json={"item": track_pants().model_dump(), "bucket": "lookalike"},
    )

    assert response.status_code == 422


def test_monthly_soft_cap_prevents_uncached_http_call(monkeypatch, tmp_path) -> None:
    configure_search(monkeypatch, tmp_path)
    (tmp_path / "serpapi.json").write_text(
        json.dumps(
            {
                "cache": {},
                "quota": {
                    "month": datetime.now(UTC).strftime("%Y-%m"),
                    "calls": 200,
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.search.httpx.get",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected HTTP")),
    )

    response = TestClient(app).post(
        "/search",
        json={"item": track_pants().model_dump(), "bucket": "related"},
    )

    assert response.status_code == 503
    assert "soft cap" in response.json()["detail"]


def test_best_fit_batch_without_image_skips_every_item(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.main.search_item",
        lambda _request: (_ for _ in ()).throw(AssertionError("unexpected search")),
    )

    response = TestClient(app).post(
        "/search/batch",
        json={"items": [track_pants().model_dump()], "bucket": "best_fit"},
    )

    assert response.status_code == 200
    assert response.json()["items"][0]["engine_used"] == "skipped_no_image"
    assert response.json()["items"][0]["results"] == []


def test_search_response_product_shape() -> None:
    response = SearchResponse(
        item=track_pants(),
        query_used="red track pants",
        engine_used="google_shopping",
        bucket="similar",
        results=[
            Product(
                title="Red pants",
                url="https://store.test/pants",
                thumbnail=None,
                price=None,
                merchant=None,
                bucket="similar",
            )
        ],
    )

    assert response.results[0].currency == "USD"