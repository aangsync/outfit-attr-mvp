from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import threading
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Literal
from urllib.parse import urlparse

import httpx
from PIL import Image
from pydantic import BaseModel, Field

from app.schema import ClothingItem
from app.settings import PROJECT_ROOT, get_settings

logger = logging.getLogger(__name__)

SearchBucket = Literal["best_fit", "similar", "related"]
CACHE_TTL = timedelta(hours=24)
CACHE_PATH = PROJECT_ROOT / ".cache" / "serpapi.json"
SERPAPI_SEARCH_URL = "https://serpapi.com/search.json"
SERPAPI_IMAGE_URL = "https://serpapi.com/image"
_state_lock = threading.Lock()

PRODUCT_NOUN_GROUPS = (
    {"belt", "waistbelt"},
    {"pant", "trouser", "jogger", "sweatpant"},
    {"jean"},
    {"skirt"},
    {"short"},
    {"blazer"},
    {"jacket", "coat"},
    {"shirt", "tee", "top", "blouse"},
    {"dress", "gown"},
    {"pump", "heel", "shoe"},
    {"sneaker", "trainer"},
    {"boot"},
    {"sandal"},
    {"bag", "purse", "tote", "clutch", "backpack"},
    {"sunglass", "eyewear", "shade"},
    {"necklace", "chain", "pendant"},
    {"earring", "hoop", "stud"},
    {"watch", "timepiece"},
    {"hat", "cap", "beanie"},
)
QUERY_STOP_WORDS = {
    "and",
    "for",
    "fashion",
    "online",
    "shop",
    "under",
    "usd",
    "women",
    "womens",
}


class SearchConfigurationError(RuntimeError):
    pass


class SearchQuotaError(RuntimeError):
    pass


class SearchProviderError(RuntimeError):
    pass

class SearchQueries(BaseModel):
    best_fit: str
    similar: str
    related: str


class Product(BaseModel):
    title: str
    url: str
    thumbnail: str | None = None
    price: float | None = None
    currency: str = "USD"
    merchant: str | None = None
    bucket: SearchBucket


class SearchRequest(BaseModel):
    item: ClothingItem
    hint: str = Field(default="", max_length=200)
    bucket: SearchBucket
    max_price: float | None = Field(default=None, gt=0)
    image_url: str = ""
    image_base64: str = ""


class SearchResponse(BaseModel):
    item: ClothingItem
    query_used: str
    engine_used: str
    bucket: SearchBucket
    results: list[Product]


class BatchSearchRequest(BaseModel):
    items: list[ClothingItem] = Field(min_length=1, max_length=8)
    hint: str = Field(default="", max_length=200)
    bucket: SearchBucket
    max_price: float | None = Field(default=None, gt=0)
    image_url: str = ""
    image_base64: str = ""


class BatchSearchResponse(BaseModel):
    items: list[SearchResponse]


def _query(parts: list[str | None], *, fallback: list[str] | None = None) -> str:
    words: list[str] = []
    for part in [*parts, *(fallback or [])]:
        if not part:
            continue
        for word in part.strip().split():
            cleaned = word.strip(".,;:!?\"'")
            if cleaned and cleaned.casefold() not in {value.casefold() for value in words}:
                words.append(cleaned)
            if len(words) == 12:
                return " ".join(words)
    for word in ("fashion", "shop", "online"):
        if len(words) >= 5:
            break
        if word not in words:
            words.append(word)
    return " ".join(words)


def _distinctive_detail(item: ClothingItem) -> str | None:
    brand = (item.brand_guess or "").casefold()
    for detail in item.visible_details:
        lowered = detail.casefold()
        if "logo" not in lowered and (not brand or brand not in lowered):
            return detail
    return item.pattern if item.pattern != "solid" else None


def _similar_fallback_query(item: ClothingItem) -> str:
    return _query([item.color_primary, item.brand_guess, item.subcategory])


def build_queries(
    item: ClothingItem, hint: str | None = None, max_price: float | None = None
) -> SearchQueries:
    detail = _distinctive_detail(item)
    item_query = " ".join(item.search_query.split())
    best_fit = item_query

    hint_words = " ".join((hint or "").strip().split()[:3]) or None
    price: int | float | None = None
    if max_price is not None:
        numeric_price = float(max_price)
        price = int(numeric_price) if numeric_price.is_integer() else numeric_price
    similar = _query(
        [
            item_query,
            hint_words,
            f"under {price} USD" if price is not None else None,
        ]
    )
    related = _query(
        [
            item.color_primary,
            item.fit or item.silhouette,
            item.subcategory,
            item.style_tags[0] if item.style_tags else None,
            item.pattern if item.pattern != "solid" else None,
            item.material_guess,
        ]
    )
    return SearchQueries(
        best_fit=best_fit,
        similar=similar,
        related=related,
    )


def _read_state() -> dict:
    if not CACHE_PATH.exists():
        return {"cache": {}, "quota": {}}
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"cache": {}, "quota": {}}


def _write_state(state: dict) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = CACHE_PATH.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(state), encoding="utf-8")
    temporary_path.replace(CACHE_PATH)


def _cache_key(*parts: object) -> str:
    payload = json.dumps(parts, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _cached_products(key: str) -> list[Product] | None:
    with _state_lock:
        entry = _read_state().get("cache", {}).get(key)
    if not entry:
        return None
    try:
        created_at = datetime.fromisoformat(entry["created_at"])
        if datetime.now(UTC) - created_at > CACHE_TTL:
            return None
        return [Product.model_validate(product) for product in entry["products"]]
    except (KeyError, TypeError, ValueError):
        return None


def _cache_products(key: str, products: list[Product]) -> None:
    with _state_lock:
        state = _read_state()
        state.setdefault("cache", {})[key] = {
            "created_at": datetime.now(UTC).isoformat(),
            "products": [product.model_dump() for product in products],
        }
        _write_state(state)


def _record_live_call(engine: str, bucket: SearchBucket) -> None:
    settings = get_settings()
    if not settings.serpapi_api_key:
        raise SearchConfigurationError("Missing SERPAPI_API_KEY.")
    month = datetime.now(UTC).strftime("%Y-%m")
    with _state_lock:
        state = _read_state()
        quota = state.setdefault("quota", {})
        if quota.get("month") != month:
            quota.update({"month": month, "calls": 0})
        if quota.get("calls", 0) >= settings.serpapi_monthly_soft_cap:
            raise SearchQuotaError("Monthly SerpAPI soft cap reached; cached results only.")
        quota["calls"] = quota.get("calls", 0) + 1
        _write_state(state)
    logger.info("Live SerpAPI call engine=%s bucket=%s", engine, bucket)


def _serpapi_get(params: dict[str, object], bucket: SearchBucket) -> dict:
    settings = get_settings()
    _record_live_call(str(params["engine"]), bucket)
    try:
        response = httpx.get(
            SERPAPI_SEARCH_URL,
            params={**params, "api_key": settings.serpapi_api_key},
            timeout=settings.serpapi_timeout_seconds,
        )
    except httpx.TimeoutException:
        raise SearchProviderError("SerpAPI request timed out.") from None
    except httpx.HTTPError:
        raise SearchProviderError("SerpAPI could not be reached.") from None
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.is_error or payload.get("error"):
        message = str(payload.get("error") or f"HTTP {response.status_code}")
        if "hasn't returned any results" in message.casefold():
            return {}
        message = message.replace(settings.serpapi_api_key, "[redacted]")
        raise SearchProviderError(f"SerpAPI error: {message}") from None
    return payload


def _usable_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    if parsed.netloc.casefold().removeprefix("www.") == "google.com" and parsed.path == "/search":
        return None
    return url


def _price(result: dict) -> float | None:
    value = result.get("extracted_price")
    if value is None and isinstance(result.get("price"), dict):
        value = result["price"].get("extracted_value")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _result_url(result: dict) -> str | None:
    direct_url = _usable_url(result.get("link") or result.get("product_link") or result.get("url"))
    if direct_url:
        return direct_url
    product_id = str(result.get("product_id") or "").strip()
    if product_id.isdigit():
        return f"https://www.google.com/shopping/product/{product_id}?gl=us"
    return None


def normalize_and_bucket(
    hits: list[dict], bucket: SearchBucket, num: int = 8
) -> list[Product]:
    products: list[Product] = []
    seen: set[str] = set()
    for hit in hits:
        title = str(hit.get("title") or "").strip()
        url = _result_url(hit)
        if not title or not url or url in seen:
            continue
        seen.add(url)
        products.append(
            Product(
                title=title,
                url=url,
                thumbnail=hit.get("thumbnail") or None,
                price=_price(hit),
                merchant=hit.get("source") or hit.get("merchant") or None,
                bucket=bucket,
            )
        )
        if len(products) == num:
            break
    return products


def _tokens(value: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9]+", value.casefold()))
    normalized: set[str] = set()
    for token in tokens:
        if token.endswith("sses"):
            token = token[:-2]
        elif token.endswith("s") and len(token) > 3:
            token = token[:-1]
        normalized.add(token)
    return normalized


def _item_nouns(item: ClothingItem) -> set[str]:
    subcategory_tokens = _tokens(item.subcategory)
    for noun_group in PRODUCT_NOUN_GROUPS:
        if subcategory_tokens & noun_group:
            return noun_group
    return subcategory_tokens


def filter_and_rank_products(
    products: list[Product], item: ClothingItem, query: str
) -> list[Product]:
    item_nouns = _item_nouns(item)
    query_tokens = _tokens(query) - QUERY_STOP_WORDS
    scored: list[tuple[int, Product]] = []
    for product in products:
        title_tokens = _tokens(product.title)
        title_noun_groups = [
            noun_group for noun_group in PRODUCT_NOUN_GROUPS if title_tokens & noun_group
        ]
        if title_noun_groups and item_nouns and not title_tokens & item_nouns:
            continue
        score = len(title_tokens & query_tokens) * 2
        if item.brand_guess and _tokens(item.brand_guess) & title_tokens:
            score += 3
        if _tokens(item.color_primary) & title_tokens:
            score += 1
        scored.append((score, product))
    return [product for _, product in sorted(scored, key=lambda entry: entry[0], reverse=True)]


def search_shopping(
    query: str,
    max_price: float | None = None,
    min_price: float | None = None,
    num: int = 8,
    *,
    bucket: SearchBucket = "similar",
) -> list[Product]:
    cache_key = _cache_key("shopping-v2", query, bucket, max_price, "us")
    cached = _cached_products(cache_key)
    if cached is not None:
        return cached[:num]
    params: dict[str, object] = {
        "engine": "google_shopping",
        "q": query,
        "hl": "en",
        "gl": "us",
        "num": 10,
    }
    if max_price is not None:
        numeric_max = float(max_price)
        params["max_price"] = int(numeric_max) if numeric_max.is_integer() else numeric_max
    if min_price is not None:
        numeric_min = float(min_price)
        params["min_price"] = int(numeric_min) if numeric_min.is_integer() else numeric_min
    payload = _serpapi_get(params, bucket)
    raw_results = [
        *payload.get("shopping_results", []),
        *payload.get("inline_shopping_results", []),
    ]
    products = normalize_and_bucket(raw_results, bucket, num)
    _cache_products(cache_key, products)
    return products


def _compress_for_lens(image_bytes: bytes) -> tuple[bytes, str]:
    with Image.open(BytesIO(image_bytes)) as image:
        image.thumbnail((1600, 1600))
        if image.mode != "RGB":
            image = image.convert("RGB")
        for quality in (85, 75, 65, 55, 45, 35):
            output = BytesIO()
            image.save(output, format="JPEG", quality=quality, optimize=True)
            if output.tell() < 500_000:
                return output.getvalue(), "image/jpeg"
    raise SearchProviderError("Image could not be compressed below 500 KB.")


def _upload_image(image_bytes: bytes, bucket: SearchBucket) -> str:
    settings = get_settings()
    compressed, content_type = _compress_for_lens(image_bytes)
    _record_live_call("google_lens_image_upload", bucket)
    try:
        response = httpx.post(
            SERPAPI_IMAGE_URL,
            data={"api_key": settings.serpapi_api_key},
            files={"image": ("outfit.jpg", compressed, content_type)},
            timeout=settings.serpapi_timeout_seconds,
        )
    except httpx.TimeoutException:
        raise SearchProviderError("SerpAPI image upload timed out.") from None
    except httpx.HTTPError:
        raise SearchProviderError("SerpAPI image upload could not be reached.") from None
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.is_error or payload.get("error"):
        message = str(payload.get("error") or f"HTTP {response.status_code}")
        message = message.replace(settings.serpapi_api_key, "[redacted]")
        raise SearchProviderError(f"SerpAPI image upload error: {message}") from None
    image_id = payload.get("image_id")
    if not image_id:
        raise SearchProviderError("SerpAPI image upload returned no image ID.")
    return str(image_id)


def _decode_image(value: str) -> bytes:
    encoded = value.split(",", 1)[1] if value.startswith("data:") and "," in value else value
    try:
        return base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise SearchProviderError("Invalid base64 image.") from exc


def _lens_candidates(payload: dict) -> list[dict]:
    candidates = [*payload.get("visual_matches", []), *payload.get("products", [])]
    for match in payload.get("visual_matches", []):
        candidates.extend(match.get("products", []))
    return candidates


def _product_like_lens_result(result: dict) -> bool:
    if _price(result) is not None:
        return True
    url = _usable_url(result.get("product_link") or result.get("link"))
    if not url:
        return False
    host = urlparse(url).netloc.casefold().removeprefix("www.")
    blocked = ("pinterest.", "reddit.", "instagram.", "facebook.", "tiktok.", "youtube.")
    if any(value in host for value in blocked):
        return False
    product_hosts = ("amazon.", "walmart.", "asos.", "shein.", "zara.", "nordstrom.", "ebay.", "etsy.", "target.", "temu.")
    return any(value in host for value in product_hosts)


def search_lens(
    image_bytes: bytes | None = None,
    image_url: str | None = None,
    query: str = "",
    content_type: str | None = None,
) -> list[Product]:
    del content_type
    public_url = _usable_url(image_url)
    if public_url:
        identity = public_url
    elif image_bytes:
        identity = hashlib.sha256(image_bytes).hexdigest()
    else:
        raise SearchProviderError("Best Fit requires an image.")
    cache_key = _cache_key("lens-v2", identity, query, "products")
    cached = _cached_products(cache_key)
    if cached is not None:
        return cached
    params: dict[str, object] = {
        "engine": "google_lens",
        "type": "products",
        "hl": "en",
        "q": query,
    }
    if public_url:
        params["url"] = public_url
    else:
        params["image_id"] = _upload_image(image_bytes or b"", "best_fit")
    payload = _serpapi_get(params, "best_fit")
    candidates = [hit for hit in _lens_candidates(payload) if _product_like_lens_result(hit)]
    products = normalize_and_bucket(candidates, "best_fit")
    _cache_products(cache_key, products)
    return products


def search_item(request: SearchRequest) -> SearchResponse:
    if not get_settings().serpapi_api_key:
        raise SearchConfigurationError("Missing SERPAPI_API_KEY.")
    queries = build_queries(request.item, request.hint, request.max_price)
    query = getattr(queries, request.bucket)
    if request.bucket == "similar":
        products = search_shopping(query, max_price=request.max_price, bucket="similar")
        products = filter_and_rank_products(products, request.item, query)
        fallback_query = _similar_fallback_query(request.item)
        if not products and fallback_query.casefold() != query.casefold():
            query = fallback_query
            products = search_shopping(
                query,
                max_price=request.max_price,
                bucket="similar",
            )
            products = filter_and_rank_products(products, request.item, query)
        engine = "google_shopping"
    elif request.bucket == "related":
        products = search_shopping(query, bucket="related")
        products = filter_and_rank_products(products, request.item, query)
        engine = "google_shopping"
    else:
        image_bytes = _decode_image(request.image_base64) if request.image_base64 else None
        products = search_lens(
            image_bytes=image_bytes,
            image_url=request.image_url or None,
            query=query,
        )
        engine = "google_lens"
        products = filter_and_rank_products(products, request.item, query)
        if not products:
            products = search_shopping(query, bucket="best_fit")
            products = filter_and_rank_products(products, request.item, query)
            engine = "google_shopping_fallback"
    return SearchResponse(
        item=request.item,
        query_used=query,
        engine_used=engine,
        bucket=request.bucket,
        results=products,
    )