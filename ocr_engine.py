"""Read receipt text with the OCR.space API (set OCR_SPACE_API_KEY in .env)."""
import io
import logging
import os
from pathlib import Path

import httpx
from PIL import Image, ImageOps

import config  # noqa: F401  (loads .env)

logger = logging.getLogger(__name__)
URL = "https://api.ocr.space/parse/image"
MAX_BYTES = 1_000_000  # free plan file limit


def _prepare(path):
    """Return (filename, bytes) under the size limit."""
    if path.suffix.lower() == ".pdf":
        data = path.read_bytes()
        if len(data) > MAX_BYTES:
            raise ValueError("PDF is over 1 MB, too large for OCR.space free plan.")
        return "receipt.pdf", data
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    while True:
        out = io.BytesIO()
        image.save(out, "JPEG", quality=85)
        if out.tell() <= MAX_BYTES:
            return "receipt.jpg", out.getvalue()
        image = image.resize((image.width * 4 // 5, image.height * 4 // 5))


def read_receipt(image_path):
    key = os.getenv("OCR_SPACE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OCR_SPACE_API_KEY is not set in .env")
    name, data = _prepare(Path(image_path))
    response = httpx.post(
        os.getenv("OCR_SPACE_URL", URL),
        headers={"apikey": key},
        files={"file": (name, data)},
        data={"language": "eng", "OCREngine": "2", "scale": "true", "detectOrientation": "true"},
        timeout=60,
    )
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or result.get("IsErroredOnProcessing"):
        error = result.get("ErrorMessage") if isinstance(result, dict) else result
        raise RuntimeError(f"OCR.space error: {error}")
    text = "\n".join(
        (page.get("ParsedText") or "").strip() for page in result.get("ParsedResults") or []
    ).strip()
    if not text:
        logger.info("OCR.space found no text in the receipt.")
    return text
