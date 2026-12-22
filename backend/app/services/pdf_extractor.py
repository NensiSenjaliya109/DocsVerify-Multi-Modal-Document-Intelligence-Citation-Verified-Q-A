"""PyMuPDF-based text, multi-column layout, and scanned-page detection service."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import fitz  # PyMuPDF

from app.config import get_settings
from app.services.ocr_service import OCRService


@dataclass
class ExtractedPageData:
    page_number: int
    width: float
    height: float
    rotation: int
    raw_text: str
    char_count: int
    is_scanned: bool
    extraction_method: str
    confidence_score: Optional[float]
    blocks: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    error_message: Optional[str] = None
    needs_review: bool = False
    page_image_bytes: Optional[bytes] = None


def _assign_columns_and_sort(blocks: List[Dict[str, Any]], page_width: float) -> List[Dict[str, Any]]:
    """Detect simple 2-column layouts and sort blocks in reading order."""
    if not blocks or page_width <= 0:
        return blocks

    mid = page_width / 2.0
    left_blocks = []
    right_blocks = []
    full_width_blocks = []

    for b in blocks:
        x0, y0, x1, y1 = b["bbox"]
        width = x1 - x0
        center = (x0 + x1) / 2.0
        if width > page_width * 0.62:
            b["column"] = 0
            full_width_blocks.append(b)
        elif center < mid and x1 <= mid + page_width * 0.08:
            b["column"] = 1
            left_blocks.append(b)
        elif center >= mid and x0 >= mid - page_width * 0.08:
            b["column"] = 2
            right_blocks.append(b)
        else:
            b["column"] = 0
            full_width_blocks.append(b)

    # Only treat as multi-column if both left & right columns have meaningful content
    if len(left_blocks) >= 2 and len(right_blocks) >= 2:
        full_width_blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
        left_blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
        right_blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
        # Split full-width headers/footers above/below columns
        col_top = min(b["bbox"][1] for b in left_blocks + right_blocks)
        headers = [b for b in full_width_blocks if b["bbox"][3] <= col_top + 10]
        others = [b for b in full_width_blocks if b["bbox"][3] > col_top + 10]
        return headers + left_blocks + right_blocks + others

    all_blocks = sorted(blocks, key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))
    for b in all_blocks:
        b["column"] = 0
    return all_blocks


class PDFTextExtractor:
    def __init__(self, ocr_service: Optional[OCRService] = None):
        self.settings = get_settings()
        self.ocr_service = ocr_service or OCRService()

    def get_page_count(self, pdf_path: str) -> int:
        with fitz.open(pdf_path) as doc:
            return len(doc)

    def extract_page(self, pdf_path: str, page_number: int) -> ExtractedPageData:
        """Extract text & layout blocks from a 1-indexed page, running OCR if scanned."""
        with fitz.open(pdf_path) as doc:
            if page_number < 1 or page_number > len(doc):
                raise ValueError(f"Page number {page_number} out of range (1..{len(doc)})")
            page = doc[page_number - 1]
            rect = page.rect
            width = float(rect.width)
            height = float(rect.height)
            rotation = int(page.rotation or 0)

            raw_blocks = page.get_text("blocks") or []
            text_blocks: List[Dict[str, Any]] = []
            for idx, blk in enumerate(raw_blocks):
                # PyMuPDF block tuple: (x0, y0, x1, y1, text, block_no, block_type)
                if len(blk) >= 7 and blk[6] != 0:  # skip image blocks
                    continue
                txt = (blk[4] or "").strip()
                if not txt:
                    continue
                text_blocks.append({
                    "text": txt,
                    "bbox": [round(float(blk[0]), 2), round(float(blk[1]), 2), round(float(blk[2]), 2), round(float(blk[3]), 2)],
                    "block_no": int(blk[5]) if len(blk) > 5 else idx,
                    "column": 0,
                    "source": "pymupdf",
                })

            text_blocks = _assign_columns_and_sort(text_blocks, width)
            native_text = "\n\n".join(b["text"] for b in text_blocks).strip()
            char_count = len(native_text)
            image_count = len(page.get_images(full=True))

            warnings: List[str] = []
            is_scanned = char_count < self.settings.ocr_min_char_threshold and image_count > 0
            needs_review = False
            error_message = None
            extraction_method = "pymupdf"
            confidence_score: Optional[float] = 0.99 if char_count >= self.settings.ocr_min_char_threshold else None
            page_image_bytes: Optional[bytes] = None
            final_text = native_text
            final_blocks = text_blocks

            if is_scanned:
                warnings.append(
                    f"Page {page_number} appears scanned ({char_count} native chars, {image_count} image(s)); invoking OCR."
                )
                dpi = self.settings.ocr_render_dpi
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                page_image_bytes = pix.tobytes("png")
                ocr_res = self.ocr_service.extract_from_image_bytes(
                    page_image_bytes,
                    page_width=width,
                    page_height=height,
                )
                warnings.extend(ocr_res.warnings)
                if ocr_res.succeeded and ocr_res.text.strip():
                    final_text = ocr_res.text.strip()
                    final_blocks = ocr_res.blocks
                    extraction_method = ocr_res.method
                    confidence_score = ocr_res.confidence
                    if ocr_res.confidence is not None and ocr_res.confidence < 0.7:
                        needs_review = True
                else:
                    extraction_method = "ocr_failed"
                    confidence_score = 0.0
                    needs_review = True
                    error_message = ocr_res.error or "OCR produced no text for scanned page."
                    warnings.append("Scanned page text could not be extracted via OCR; flagged for review.")
            elif char_count == 0:
                warnings.append(f"Page {page_number} contains no extractable text or images.")
                needs_review = True

            return ExtractedPageData(
                page_number=page_number,
                width=width,
                height=height,
                rotation=rotation,
                raw_text=final_text,
                char_count=len(final_text),
                is_scanned=is_scanned,
                extraction_method=extraction_method,
                confidence_score=confidence_score,
                blocks=final_blocks,
                warnings=warnings,
                error_message=error_message,
                needs_review=needs_review,
                page_image_bytes=page_image_bytes,
            )
