from __future__ import annotations

import base64

from openai import OpenAI

from app.schema import OutfitAnalysis
from app.settings import get_settings

SYSTEM_PROMPT = """You extract shoppable clothing metadata from a photo.

Goal: describe each visible garment the way a shopper would search on Shein, Amazon, Temu, or Fashion Nova.

Visibility rules:
- List only garments and accessories that are actually visible.
- If the photo is cropped, do not invent bottoms, shoes, or bags that are out of frame.
- Layered clothes: list each visible layer as its own item (jacket over tee = 2 items).
- People in the background are not items unless the user photo is clearly of them.
- For every item, estimate a tight bounding_box using normalized image coordinates:
    x and y are the top-left corner; width and height are the item dimensions; all values are 0 to 1.
    Include the complete visible item with minimal surrounding clothing.
    For small accessories, isolate the accessory itself: a belt box should include the belt and buckle,
    but exclude as much of the trousers, skirt, or dress beneath it as possible.

Color rules:
- color_primary = the garment body color, not the print.
- color_secondary = extra garment colors only (trim, panels).
- Print colors belong in visible_details and palette, not color_primary.
- palette = 3 to 6 dominant colors from the outfit, lowercase.

Field style:
- Use short lowercase tokens unless a proper name is required.
- visible_details: 2 to 6 short fragments, not sentences.
  Good: "mickey-style graphic", "phone print", "short sleeve"
  Bad: "printed cartoon graphic of a character resembling Mickey Mouse holding a phone"
- style_tags: 2 to 4 short labels such as casual, streetwear, y2k, beach.
- subcategory: specific item name, e.g. "graphic tee", "wide-leg jeans".
- For tops, always fill sleeve and neckline when visible.
- For bottoms, always fill rise and length when visible.
- For shoes, always fill heel_or_sole when visible.
- material_guess only if the photo supports it.
- brand_guess only if a readable logo or unmistakable brand mark is visible.
  A character graphic is a style cue, not a confirmed brand. Put that in style_tags / visible_details.

search_query rules:
- 5 to 10 words.
- Marketplace query, not a caption.
- Include color + item + 1 or 2 distinctive traits.
- Good: "white mickey mouse graphic tee"
- Bad: "white graphic cartoon t-shirt"
- Bad: long descriptions with commas or quotes.

Confidence:
- High (0.85+) only when the item is clearly visible and attributes are obvious.
- Lower confidence when cropped, blurry, back-facing, or heavily occluded.

If the image is not fashion-related, return items [] and explain in notes.
"""

USER_PROMPT = """Analyze this outfit photo.

Return one structured item per visible garment or accessory.
Prefer shoppable attributes over captions. Fill sleeve, neckline, fit, and details when a top is visible.
Always include jewelry and small accessories when they are visible: necklace, earrings, watch, belt, sunglasses, bag hardware."""

HINT_PROMPT = """User notes (treat as hints, not as facts to invent):
{hint}

If the user mentions a specific item, look for it and include it if it is actually visible.
Do not add items that are not in the photo just because the user mentioned them."""


class AnalyzerConfigurationError(RuntimeError):
    pass


def encode_image(image_bytes: bytes, content_type: str) -> str:
    b64 = base64.b64encode(image_bytes).decode("utf-8")
    return f"data:{content_type};base64,{b64}"


def build_user_prompt(hint: str | None = None) -> str:
    normalized_hint = (hint or "").strip()
    if not normalized_hint:
        return USER_PROMPT
    return f"{USER_PROMPT}\n\n{HINT_PROMPT.format(hint=normalized_hint)}"


def analyze_image(
    image_bytes: bytes, content_type: str, hint: str | None = None
) -> OutfitAnalysis:
    settings = get_settings()
    if not settings.openai_api_key:
        raise AnalyzerConfigurationError(
            "Missing OPENAI_API_KEY. Copy .env.example to .env and add your key."
        )

    client = OpenAI(
        api_key=settings.openai_api_key,
        timeout=settings.openai_timeout_seconds,
        max_retries=1,
    )
    data_url = encode_image(image_bytes, content_type)

    kwargs: dict = {
        "model": settings.openai_model,
        "input": [
            {
                "role": "system",
                "content": [{"type": "input_text", "text": SYSTEM_PROMPT}],
            },
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": build_user_prompt(hint)},
                    {"type": "input_image", "image_url": data_url, "detail": "high"},
                ],
            },
        ],
        "text_format": OutfitAnalysis,
    }

    # Reasoning effort is supported by newer OpenAI reasoning models such as Astra.
    if settings.openai_reasoning_effort and "astra" in settings.openai_model.lower():
        kwargs["reasoning"] = {"effort": settings.openai_reasoning_effort}

    response = client.responses.parse(**kwargs)
    analysis = response.output_parsed
    if analysis is None:
        raise RuntimeError("Model did not return parsed outfit metadata.")
    return analysis
