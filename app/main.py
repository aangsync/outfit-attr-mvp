import logging
import warnings
from io import BytesIO
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from app.analyzer import AnalyzerConfigurationError, analyze_image
from app.schema import OutfitAnalysis
from app.search import (
    BatchSearchRequest,
    BatchSearchResponse,
    SearchConfigurationError,
    SearchProviderError,
    SearchQuotaError,
    SearchRequest,
    SearchResponse,
    build_queries,
    search_item,
)
from app.settings import get_settings

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Outfit Attribute MVP",
    description="Upload an outfit photo and get structured clothing metadata.",
    version="0.1.0",
)

STATIC_DIR = Path(__file__).parent / "static"
IMAGE_FORMATS = {
    "JPEG": ("image/jpeg", "JPEG"),
    "PNG": ("image/png", "PNG"),
    "WEBP": ("image/webp", "WEBP"),
}
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def prepare_image(image_bytes: bytes, max_image_pixels: int) -> tuple[bytes, str]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(image_bytes)) as image:
                image.load()
                output_format = IMAGE_FORMATS.get(image.format or "")
                if output_format is None:
                    raise HTTPException(
                        status_code=400,
                        detail="Unsupported image format. Use JPEG, PNG, or WebP.",
                    )
                if image.width * image.height > max_image_pixels:
                    raise HTTPException(
                        status_code=400,
                        detail="Image dimensions are too large.",
                    )

                content_type, pillow_format = output_format
                clean_image = ImageOps.exif_transpose(image)
                if pillow_format == "JPEG" and clean_image.mode != "RGB":
                    clean_image = clean_image.convert("RGB")

                output = BytesIO()
                clean_image.save(output, format=pillow_format)
                return output.getvalue(), content_type
    except HTTPException:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(status_code=400, detail="Image dimensions are too large.")
    except (UnidentifiedImageError, OSError):
        raise HTTPException(status_code=400, detail="File is not a valid image.")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/search", response_model=SearchResponse)
def search(request: SearchRequest) -> SearchResponse:
    if request.bucket == "best_fit" and not (
        request.image_url or request.image_base64
    ):
        raise HTTPException(status_code=422, detail="Best Fit requires an image.")
    try:
        return search_item(request)
    except (SearchConfigurationError, SearchQuotaError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SearchProviderError as exc:
        logger.warning("Product search failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/search/batch", response_model=BatchSearchResponse)
def search_batch(request: BatchSearchRequest) -> BatchSearchResponse:
    responses: list[SearchResponse] = []
    for item in request.items:
        item_request = SearchRequest(
            item=item,
            hint=request.hint,
            bucket=request.bucket,
            max_price=request.max_price,
            image_url=request.image_url,
            image_base64=request.image_base64,
        )
        if request.bucket == "best_fit" and not (
            request.image_url or request.image_base64
        ):
            responses.append(
                SearchResponse(
                    item=item,
                    query_used=build_queries(
                        item, request.hint, request.max_price
                    ).best_fit,
                    engine_used="skipped_no_image",
                    bucket="best_fit",
                    results=[],
                )
            )
            continue
        try:
            responses.append(search_item(item_request))
        except (SearchConfigurationError, SearchQuotaError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except SearchProviderError as exc:
            logger.warning("Batch product search failed: %s", exc)
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    return BatchSearchResponse(items=responses)


@app.post("/analyze", response_model=OutfitAnalysis)
async def analyze(
    file: UploadFile = File(...),
    hint: str | None = Form(default=None, max_length=1000),
) -> OutfitAnalysis:
    settings = get_settings()
    image_bytes = await file.read(settings.max_image_bytes + 1)
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Empty file.")
    if len(image_bytes) > settings.max_image_bytes:
        max_megabytes = settings.max_image_bytes // (1024 * 1024)
        raise HTTPException(
            status_code=400, detail=f"Image is larger than {max_megabytes}MB."
        )

    clean_image_bytes, content_type = prepare_image(
        image_bytes, settings.max_image_pixels
    )

    try:
        return await run_in_threadpool(
            analyze_image, clean_image_bytes, content_type, hint
        )
    except AnalyzerConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Vision analysis failed")
        raise HTTPException(
            status_code=502, detail="Vision analysis failed. Try again later."
        ) from exc
