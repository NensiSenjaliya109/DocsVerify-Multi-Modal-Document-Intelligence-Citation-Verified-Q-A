"""OCR service supporting Tesseract and PaddleOCR with graceful failure reporting."""

import io
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from PIL import Image

from app.config import get_settings
from app.logging_config import get_logger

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
