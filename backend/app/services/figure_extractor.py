"""Figure and chart extraction service using PyMuPDF."""

import re
from dataclasses import dataclass, field
from typing import List, Optional

import fitz  # PyMuPDF

from app.logging_config import get_logger
from app.services.ocr_service import OCRService
from app.storage import LocalFileStorage

logger = get_logger(__name__)

CAPTION_RE = re.compile(r"(Figure|Fig\.?|Chart|Graph|Exhibit)\s*(\d+[A-Za-z]?)\s*[:.\-–]?\s*(.*)", re.IGNORECASE)


@dataclass
class ExtractedFigureData:
    page_number: int
    figure_index: int
    figure_type: str  # figure | chart | image
    caption: Optional[str]
    reference_label: Optional[str]
    image_path: Optional[str]
    ocr_text: Optional[str]
    bbox: Optional[List[float]]
    width: int
    height: int
    extraction_method: str
    confidence_score: float
    needs_review: bool = False
    warnings: List[str] = field(default_factory=list)


class FigureExtractor:
    def __init__(self, storage: Optional[LocalFileStorage] = None, ocr_service: Optional[OCRService] = None):
        self.storage = storage or LocalFileStorage()
        self.ocr_service = ocr_service or OCRService()

    def extract_figures_from_page(
        self,
        pdf_path: str,
        document_id: str,
        page_number: int,
        page_text: str = "",
        skip_full_page_scan: bool = False,
    ) -> List[ExtractedFigureData]:
        results: List[ExtractedFigureData] = []
        captions = self._find_captions(page_text)

        with fitz.open(pdf_path) as doc:
            if page_number < 1 or page_number > len(doc):
                return []
            page = doc[page_number - 1]
            page_area = max(1.0, page.rect.width * page.rect.height)
            images = page.get_images(full=True)
            seen_xrefs = set()

            for img_info in images:
                xref = img_info[0]
                if xref in seen_xrefs:
                    continue
                seen_xrefs.add(xref)
                try:
                    rects = page.get_image_rects(xref)
                    bbox_obj = rects[0] if rects else None
                    if bbox_obj:
                        img_area = bbox_obj.width * bbox_obj.height
                        if skip_full_page_scan and (img_area / page_area) > 0.78:
                            continue
                        if img_area < 2500:  # ignore tiny icons/logos
                            continue
                        bbox = [round(bbox_obj.x0, 2), round(bbox_obj.y0, 2), round(bbox_obj.x1, 2), round(bbox_obj.y1, 2)]
                    else:
                        bbox = None

                    base_img = doc.extract_image(xref)
                    ext = base_img.get("ext", "png")
                    img_bytes = base_img.get("image", b"")
                    w = int(base_img.get("width", 0))
                    h = int(base_img.get("height", 0))
                    if not img_bytes or w < 40 or h < 40:
                        continue

                    fig_idx = len(results)
                    filename = f"{document_id}_p{page_number}_fig{fig_idx}.{ext}"
                    rel_path = self.storage.save_bytes(img_bytes, "figures", filename)

                    cap_label, cap_text = captions[fig_idx] if fig_idx < len(captions) else (None, None)
                    fig_type = "chart" if (cap_label and "chart" in cap_label.lower()) or (cap_text and "chart" in cap_text.lower()) else "figure"

                    results.append(ExtractedFigureData(
                        page_number=page_number,
                        figure_index=fig_idx,
                        figure_type=fig_type,
                        caption=cap_text,
                        reference_label=cap_label,
                        image_path=rel_path,
                        ocr_text=None,
                        bbox=bbox,
                        width=w,
                        height=h,
                        extraction_method="pymupdf_image",
                        confidence_score=0.90 if cap_text else 0.78,
                        needs_review=cap_text is None,
                        warnings=[] if cap_text else ["No caption detected near embedded figure."],
                    ))
                except Exception as exc:
                    logger.warning("figure_extract_error", page=page_number, xref=xref, error=str(exc))

        return results

    def _find_captions(self, page_text: str) -> List[tuple]:
        matches = []
        for line in (page_text or "").splitlines():
            m = CAPTION_RE.search(line.strip())
            if m:
                label = f"{m.group(1)} {m.group(2)}"
                matches.append((label, line.strip()))
        return matches
