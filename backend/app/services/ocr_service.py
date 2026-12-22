"""OCR service supporting Tesseract and PaddleOCR with graceful failure reporting."""

import io
import random
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from PIL import Image

from app.config import get_settings
from app.logging_config import get_logger
from app.services.rate_limiter import api_rate_limiter

logger = get_logger(__name__)


@dataclass
class OCRResult:
    text: str
    method: str
    confidence: Optional[float]
    blocks: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    error: Optional[str] = None
    succeeded: bool = True


class OCRService:
    def __init__(self, provider: Optional[str] = None):
        settings = get_settings()
        self.provider = (provider or settings.ocr_provider).lower()
        self.tesseract_cmd = settings.tesseract_cmd
        self._paddle_engine = None

    def extract_from_image_bytes(
        self,
        image_bytes: bytes,
        page_width: float = 0.0,
        page_height: float = 0.0,
    ) -> OCRResult:
        if self.provider == "none":
            return OCRResult(
                text="",
                method="ocr_disabled",
                confidence=None,
                warnings=["OCR provider is disabled via OCR_PROVIDER=none."],
                error=None,
                succeeded=False,
            )

        try:
            image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        except Exception as exc:
            return OCRResult(
                text="",
                method=f"ocr_{self.provider}",
                confidence=0.0,
                warnings=[f"Failed to decode page image for OCR: {exc}"],
                error=str(exc),
                succeeded=False,
            )

        if self.provider == "gemini":
            return self._run_gemini_vision(image_bytes, page_width, page_height)

        if self.provider == "paddleocr":
            paddle_res = self._run_paddleocr(image, page_width, page_height)
            if paddle_res.succeeded and paddle_res.text.strip():
                return paddle_res
            # Automatic fallback to Tesseract when PaddleOCR is unavailable or fails
            tess_res = self._run_tesseract(image, page_width, page_height)
            if tess_res.succeeded and tess_res.text.strip():
                tess_res.warnings = [
                    f"PaddleOCR unavailable/failed ({paddle_res.error or 'no text'}); fell back to Tesseract OCR."
                ] + tess_res.warnings
                return tess_res
            # Neither succeeded: preserve both warnings explicitly (no silent data loss)
            combined_warnings = list(dict.fromkeys(paddle_res.warnings + tess_res.warnings))
            return OCRResult(
                text="",
                method="ocr_failed",
                confidence=0.0,
                warnings=combined_warnings,
                error=paddle_res.error or tess_res.error or "Both PaddleOCR and Tesseract failed.",
                succeeded=False,
            )
        return self._run_tesseract(image, page_width, page_height)

    def _run_tesseract(self, image: Image.Image, page_width: float, page_height: float) -> OCRResult:
        try:
            import pytesseract
            from pytesseract import Output

            pytesseract.pytesseract.tesseract_cmd = self.tesseract_cmd
            data = pytesseract.image_to_data(image, output_type=Output.DICT)
            img_w, img_h = image.size
            scale_x = (page_width / img_w) if (page_width and img_w) else 1.0
            scale_y = (page_height / img_h) if (page_height and img_h) else 1.0

            words: List[str] = []
            confidences: List[float] = []
            line_groups: Dict[tuple, Dict[str, Any]] = {}

            n = len(data.get("text", []))
            for i in range(n):
                word = (data["text"][i] or "").strip()
                if not word:
                    continue
                conf_raw = float(data["conf"][i]) if str(data["conf"][i]) not in ("", "-1") else None
                if conf_raw is not None and conf_raw >= 0:
                    confidences.append(conf_raw / 100.0)
                x0 = data["left"][i] * scale_x
                y0 = data["top"][i] * scale_y
                x1 = (data["left"][i] + data["width"][i]) * scale_x
                y1 = (data["top"][i] + data["height"][i]) * scale_y
                words.append(word)
                key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
                if key not in line_groups:
                    line_groups[key] = {"words": [], "bbox": [x0, y0, x1, y1]}
                else:
                    b = line_groups[key]["bbox"]
                    line_groups[key]["bbox"] = [min(b[0], x0), min(b[1], y0), max(b[2], x1), max(b[3], y1)]
                line_groups[key]["words"].append(word)

            blocks = [
                {
                    "text": " ".join(v["words"]),
                    "bbox": [round(c, 2) for c in v["bbox"]],
                    "block_no": idx,
                    "column": 0,
                    "source": "ocr_tesseract",
                }
                for idx, v in enumerate(line_groups.values())
                if v["words"]
            ]
            avg_conf = round(sum(confidences) / len(confidences), 4) if confidences else None
            warnings: List[str] = []
            if avg_conf is not None and avg_conf < 0.6:
                warnings.append(f"Low OCR confidence ({avg_conf:.2f}); manual review recommended.")
            return OCRResult(
                text="\n".join(b["text"] for b in blocks),
                method="ocr_tesseract",
                confidence=avg_conf,
                blocks=blocks,
                warnings=warnings,
                succeeded=True,
            )
        except Exception as exc:
            msg = f"Tesseract OCR failed: {exc}"
            logger.warning("ocr_tesseract_failed", error=str(exc))
            return OCRResult(
                text="",
                method="ocr_tesseract",
                confidence=0.0,
                warnings=[msg, "Ensure Tesseract OCR binary is installed or run via Docker Compose."],
                error=msg,
                succeeded=False,
            )

    def _run_paddleocr(self, image: Image.Image, page_width: float, page_height: float) -> OCRResult:
        try:
            import numpy as np
            from paddleocr import PaddleOCR

            if self._paddle_engine is None:
                self._paddle_engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
            arr = np.array(image)
            img_w, img_h = image.size
            scale_x = (page_width / img_w) if (page_width and img_w) else 1.0
            scale_y = (page_height / img_h) if (page_height and img_h) else 1.0

            results = self._paddle_engine.ocr(arr, cls=True) or []
            blocks: List[Dict[str, Any]] = []
            confidences: List[float] = []
            for idx, line in enumerate(results[0] if results and results[0] else []):
                quad, (text, conf) = line
                xs = [pt[0] * scale_x for pt in quad]
                ys = [pt[1] * scale_y for pt in quad]
                confidences.append(float(conf))
                blocks.append({
                    "text": text,
                    "bbox": [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)],
                    "block_no": idx,
                    "column": 0,
                    "source": "ocr_paddleocr",
                })
            avg_conf = round(sum(confidences) / len(confidences), 4) if confidences else None
            warnings: List[str] = []
            if avg_conf is not None and avg_conf < 0.6:
                warnings.append(f"Low PaddleOCR confidence ({avg_conf:.2f}); manual review recommended.")
            return OCRResult(
                text="\n".join(b["text"] for b in blocks),
                method="ocr_paddleocr",
                confidence=avg_conf,
                blocks=blocks,
                warnings=warnings,
                succeeded=True,
            )
        except Exception as exc:
            msg = f"PaddleOCR failed: {exc}"
            logger.warning("ocr_paddleocr_failed", error=str(exc))
            return OCRResult(
                text="",
                method="ocr_paddleocr",
                confidence=0.0,
                warnings=[msg],
                error=msg,
                succeeded=False,
            )

    def _run_gemini_vision(
        self,
        image_bytes: bytes,
        page_width: float,
        page_height: float,
    ) -> OCRResult:
        """Cloud OCR via Gemini Vision (google-genai) — requires no system binaries."""
        settings = get_settings()
        if not settings.gemini_api_key:
            msg = "Gemini Vision OCR selected (OCR_PROVIDER=gemini) but GEMINI_API_KEY is not set."
            logger.warning("ocr_gemini_missing_key")
            return OCRResult(
                text="",
                method="ocr_gemini",
                confidence=0.0,
                warnings=[msg],
                error=msg,
                succeeded=False,
            )

        est_tokens = 300
        last_err: Optional[Exception] = None
        for attempt in range(settings.llm_max_retries + 1):
            if not api_rate_limiter.can_proceed(est_tokens):
                if attempt < settings.llm_max_retries:
                    delay = settings.llm_retry_base_delay_seconds * (2 ** attempt)
                    time.sleep(min(delay + random.uniform(0.0, 0.4), 30.0))
                    continue
                msg = "Local API rate limit exceeded (RPM/TPM) while running Gemini Vision OCR."
                return OCRResult(
                    text="",
                    method="ocr_gemini",
                    confidence=0.0,
                    warnings=[msg],
                    error=msg,
                    succeeded=False,
                )
            try:
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=settings.gemini_api_key)
                prompt = (
                    "Transcribe ALL visible text from this scanned document page verbatim. "
                    "Preserve line breaks, table columns (using |), numbers, dates, and symbols. "
                    "Do not summarize or add commentary."
                )
                image_part = types.Part.from_bytes(data=image_bytes, mime_type="image/png")
                resp = client.models.generate_content(
                    model=settings.gemini_llm_model,
                    contents=[prompt, image_part],
                )
                text = (resp.text or "").strip()
                usage = getattr(resp, "usage_metadata", None)
                total_tokens = int(getattr(usage, "total_token_count", est_tokens) or est_tokens)
                api_rate_limiter.record(total_tokens)

                lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                pw = page_width or 612.0
                ph = page_height or 792.0
                line_h = ph / max(len(lines), 1)
                blocks: List[Dict[str, Any]] = [
                    {
                        "text": ln,
                        "bbox": [
                            round(pw * 0.05, 2),
                            round(i * line_h, 2),
                            round(pw * 0.95, 2),
                            round((i + 1) * line_h, 2),
                        ],
                        "block_no": i,
                        "column": 0,
                        "source": "ocr_gemini",
                    }
                    for i, ln in enumerate(lines)
                ]
                return OCRResult(
                    text=text,
                    method="ocr_gemini",
                    confidence=0.88 if text else 0.0,
                    blocks=blocks,
                    warnings=[] if text else ["Gemini Vision OCR returned empty text for this page."],
                    error=None if text else "Empty OCR output.",
                    succeeded=bool(text),
                )
            except Exception as exc:
                last_err = exc
                err_low = str(exc).lower()
                is_rl = any(tok in err_low for tok in ("429", "resource_exhausted", "rate limit", "quota"))
                logger.warning("ocr_gemini_retry", attempt=attempt, rate_limited=is_rl, error=str(exc))
                if attempt < settings.llm_max_retries:
                    base = settings.llm_retry_base_delay_seconds * (2.5 if is_rl else 1.0)
                    delay = base * (2 ** attempt)
                    time.sleep(min(delay + random.uniform(0.0, 0.4), 30.0))

        msg = f"Gemini Vision OCR failed after {settings.llm_max_retries + 1} attempts: {last_err}"
        return OCRResult(
            text="",
            method="ocr_gemini",
            confidence=0.0,
            warnings=[msg],
            error=msg,
            succeeded=False,
        )
