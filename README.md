# Outfit Attribute MVP

Upload an outfit photo and receive structured, shoppable metadata for each visible garment and accessory. The response includes categories, colors, fit, materials, details, style tags, confidence, and search queries.

## Requirements

- Python 3.11+
- An [OpenAI API key](https://platform.openai.com/api-keys)

## Setup

```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env`, then set `OPENAI_API_KEY`. The real `.env` is ignored by Git.

```bash
python -m uvicorn app.main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000), upload a JPEG, PNG, or WebP image, and optionally provide a hint. Hints guide attention but do not cause the analyzer to invent items. Images are re-encoded without EXIF metadata before being sent to OpenAI.

## API

```bash
curl -X POST http://127.0.0.1:8000/analyze \
  -F "file=@/path/to/outfit.jpg" \
  -F "hint=this is the bag I care about"
```

The endpoint returns an `OutfitAnalysis` JSON object with an `items` array. Invalid files and oversized images are rejected before analysis.

## Tests

```bash
python -m pytest -q
```

Tests exercise schema validation, prompt construction, configuration reloads, image sanitization, request limits, and API error handling without spending API credits.

## Scope

This is a local proof of concept. Add authentication and rate limiting before exposing `/analyze` publicly because each successful request can incur OpenAI API charges.
