"""Table extraction using pdfplumber (with optional Camelot hook) and multi-page continuation detection."""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import pdfplumber

from app.config import get_settings
from app.logging_config import get_logger

logger = get_logger(__name__)

YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
NUMBER_RE = re.compile(r"^\s*[\$\€\£]?\s*\(?(-?\d{1,3}(?:,\d{3})*(?:\.\d+)?|-?\d+(?:\.\d+)?)\)?\s*(%|million|billion|thousand|M|B|K)?\s*$", re.IGNORECASE)


def parse_numeric_value(raw: str) -> Tuple[Optional[float], Optional[str]]:
    """Parse numeric cell value and unit safely (handles $, commas, parentheses for negatives, %)."""
    if raw is None:
        return None, None
    s = str(raw).strip()
    if not s or s in {"-", "—", "–", "N/A", "n/a", "nil"}:
        return None, None

    is_negative = s.startswith("(") and s.endswith(")")
    unit: Optional[str] = None
    if "$" in s:
        unit = "USD"
    elif "€" in s:
        unit = "EUR"
    elif "£" in s:
        unit = "GBP"
    if "%" in s:
        unit = "%"

    match = NUMBER_RE.match(s)
    if not match:
        return None, None
    num_str = match.group(1).replace(",", "")
    suffix = match.group(2)
    try:
        val = float(num_str)
    except ValueError:
        return None, None
    if is_negative and val > 0:
        val = -val
    if suffix:
        low = suffix.lower()
        if low == "%":
            unit = "%"
        elif low in ("million", "m"):
            unit = (unit + " millions") if unit else "millions"
        elif low in ("billion", "b"):
            unit = (unit + " billions") if unit else "billions"
        elif low in ("thousand", "k"):
            unit = (unit + " thousands") if unit else "thousands"
    return val, unit


def extract_year_from_text(text: str | None) -> Optional[int]:
    if not text:
        return None
    m = YEAR_RE.search(str(text))
    return int(m.group(1)) if m else None


@dataclass
class ExtractedTableData:
    page_number: int
    table_index: int
    title: Optional[str]
    headers: List[str]
    rows: List[List[str]]  # data rows excluding header
    cell_bboxes: List[List[Optional[List[float]]]]
    bbox: Optional[List[float]]
    extraction_method: str
    confidence_score: float
    needs_review: bool = False
    warnings: List[str] = field(default_factory=list)
    raw_json: List[List[str]] = field(default_factory=list)


class TableExtractor:
    def __init__(self):
        self.settings = get_settings()

    def extract_tables_from_page(self, pdf_path: str, page_number: int) -> List[ExtractedTableData]:
        """Extract tables from a single 1-indexed page with cell bounding boxes."""
        results: List[ExtractedTableData] = []
        try:
            with pdfplumber.open(pdf_path) as pdf:
                if page_number < 1 or page_number > len(pdf.pages):
                    return []
                page = pdf.pages[page_number - 1]
                # Try strict line-based strategy first, then relaxed text-alignment if none found
                tables = page.find_tables(table_settings={
                    "vertical_strategy": "lines",
                    "horizontal_strategy": "lines",
                })
                method = "pdfplumber_lines"
                if not tables:
                    tables = page.find_tables(table_settings={
                        "vertical_strategy": "text",
                        "horizontal_strategy": "text",
                        "min_words_vertical": 3,
                        "min_words_horizontal": 2,
                    })
                    method = "pdfplumber_text"

                for idx, tbl in enumerate(tables):
                    raw_rows = tbl.extract() or []
                    cleaned_rows: List[List[str]] = []
                    for r in raw_rows:
                        row_vals = [re.sub(r"\s+", " ", (c or "")).strip() for c in r]
                        if any(row_vals):
                            cleaned_rows.append(row_vals)
                    if len(cleaned_rows) < 2:
                        continue

                    col_count = max(len(r) for r in cleaned_rows)
                    if col_count < 2:
                        continue

                    # Guard against two-column prose layouts being misclassified as tables by text fallback
                    if method == "pdfplumber_text" and self._looks_like_prose_layout(cleaned_rows):
                        logger.debug("skipping_prose_false_table", page=page_number, table_index=idx)
                        continue

                    # Normalize row lengths
                    for r in cleaned_rows:
                        while len(r) < col_count:
                            r.append("")

                    headers = cleaned_rows[0]
                    data_rows = cleaned_rows[1:]
                    bbox = [round(float(x), 2) for x in tbl.bbox] if tbl.bbox else None

                    # Extract nearby caption/title above table
                    title = self._find_table_title(page, bbox)

                    # Extract approximate cell bounding boxes from pdfplumber row/cell geometry
                    cell_bboxes = self._build_cell_bboxes(tbl, len(data_rows), col_count, bbox)

                    warnings: List[str] = []
                    needs_review = False
                    empty_cells = sum(1 for r in data_rows for c in r if not c)
                    total_cells = max(1, len(data_rows) * col_count)
                    sparsity = empty_cells / total_cells
                    confidence = 0.92 if method == "pdfplumber_lines" else 0.72
                    if sparsity > 0.5:
                        confidence -= 0.15
                        warnings.append(f"High empty-cell ratio ({sparsity:.0%}) in table {idx + 1} on page {page_number}.")
                        needs_review = True
                    if all(not h for h in headers):
                        confidence -= 0.18
                        warnings.append(f"Table {idx + 1} on page {page_number} has empty headers; flagged for review.")
                        needs_review = True
                    if method == "pdfplumber_text":
                        warnings.append("Extracted using text-alignment fallback (no explicit grid lines).")
                        needs_review = True

                    results.append(ExtractedTableData(
                        page_number=page_number,
                        table_index=idx,
                        title=title,
                        headers=headers,
                        rows=data_rows,
                        cell_bboxes=cell_bboxes,
                        bbox=bbox,
                        extraction_method=method,
                        confidence_score=round(max(0.2, confidence), 3),
                        needs_review=needs_review,
                        warnings=warnings,
                        raw_json=cleaned_rows,
                    ))
        except Exception as exc:
            logger.warning("table_extraction_failed", page=page_number, error=str(exc))
            raise
        return results

    def _looks_like_prose_layout(self, rows: List[List[str]]) -> bool:
        """Heuristic to reject multi-column narrative prose chopped into fake columns by text fallback."""
        non_empty = [c.strip() for r in rows for c in r if c and c.strip()]
        if not non_empty:
            return True
        col_counts = [len(r) for r in rows]
        numeric_cells = sum(1 for c in non_empty if parse_numeric_value(c)[0] is not None)
        numeric_ratio = numeric_cells / len(non_empty)
        avg_len = sum(len(c) for c in non_empty) / len(non_empty)

        # Detect mid-word splits caused by pdfplumber text strategy slicing prose vertically
        # e.g. ["Apex Tec", "hnologies", "Form 10-K Ann", "ual Report"]
        split_pairs = 0
        adjacent_pairs = 0
        for r in rows:
            for i in range(len(r) - 1):
                left = (r[i] or "").strip()
                right = (r[i + 1] or "").strip()
                if not left or not right:
                    continue
                adjacent_pairs += 1
                if left[-1].isalpha() and right[0].islower() and len(left) >= 4:
                    split_pairs += 1
        if adjacent_pairs >= 4 and (split_pairs / adjacent_pairs) >= 0.15:
            return True

        # Borderless tables with zero/near-zero standalone numeric cells and long joined lines are prose
        avg_row_chars = sum(sum(len(c) for c in r if c) for r in rows) / max(1, len(rows))
        if numeric_ratio < 0.08 and avg_row_chars > 45:
            return True
        if max(col_counts, default=0) <= 2 and numeric_ratio < 0.15 and avg_len > 28:
            return True
        long_prose_cells = sum(1 for c in non_empty if len(c) > 65 or (". " in c and numeric_ratio < 0.25))
        if (long_prose_cells / len(non_empty)) >= 0.35 and numeric_ratio < 0.25:
            return True
        return False

    def _find_table_title(self, page: Any, table_bbox: Optional[List[float]]) -> Optional[str]:
        if not table_bbox:
            return None
        try:
            top_y = max(0, table_bbox[1] - 42)
            crop_bbox = (0, top_y, page.width, table_bbox[1])
            cropped = page.crop(crop_bbox)
            text = (cropped.extract_text() or "").strip()
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            if lines:
                candidate = lines[-1]
                if len(candidate) <= 180:
                    return candidate
        except Exception:
            pass
        return None

    def _build_cell_bboxes(
        self,
        tbl: Any,
        num_data_rows: int,
        col_count: int,
        table_bbox: Optional[List[float]],
    ) -> List[List[Optional[List[float]]]]:
        bboxes: List[List[Optional[List[float]]]] = []
        try:
            tbl_rows = tbl.rows or []
            # Skip header row (index 0)
            for r_idx in range(1, min(len(tbl_rows), num_data_rows + 1)):
                row_obj = tbl_rows[r_idx]
                row_boxes: List[Optional[List[float]]] = []
                cells = getattr(row_obj, "cells", []) or []
                for c_idx in range(col_count):
                    if c_idx < len(cells) and cells[c_idx]:
                        row_boxes.append([round(float(v), 2) for v in cells[c_idx]])
                    else:
                        row_boxes.append(table_bbox)
                bboxes.append(row_boxes)
        except Exception:
            pass
        while len(bboxes) < num_data_rows:
            bboxes.append([table_bbox] * col_count)
        return bboxes


def evaluate_table_continuation(
    prev_headers: List[str],
    prev_col_count: int,
    prev_title: Optional[str],
    curr_headers: List[str],
    curr_col_count: int,
    curr_title: Optional[str],
    curr_page: int,
    prev_page: int,
) -> Tuple[bool, float, bool]:
    """Return (is_continuation, confidence, is_uncertain) between consecutive-page tables."""
    if curr_page != prev_page + 1:
        return False, 0.0, False
    if prev_col_count != curr_col_count or prev_col_count == 0:
        return False, 0.0, False

    def norm(items: List[str]) -> List[str]:
        return [re.sub(r"\s+", " ", (i or "").strip().lower()) for i in items]

    p_norm = norm(prev_headers)
    c_norm = norm(curr_headers)
    exact_matches = sum(1 for a, b in zip(p_norm, c_norm) if a and a == b)
    header_similarity = exact_matches / max(1, len(p_norm))

    curr_title_low = (curr_title or "").lower()
    has_continued_marker = "continued" in curr_title_low or "cont." in curr_title_low

    confidence = 0.0
    if header_similarity >= 0.99:
        confidence = 0.92 if has_continued_marker else 0.85
    elif header_similarity >= 0.6:
        confidence = 0.68 + (0.12 if has_continued_marker else 0.0)
    elif has_continued_marker:
        confidence = 0.66
    else:
        # First row of next page might be a data row (no repeated header)
        numeric_ratio = sum(1 for c in curr_headers if parse_numeric_value(c)[0] is not None) / max(1, len(curr_headers))
        if numeric_ratio >= 0.4:
            confidence = 0.62

    threshold = get_settings().multi_page_table_confidence_threshold
    if confidence >= threshold:
        return True, round(confidence, 3), False
    if confidence >= 0.55:
        # Uncertain join: flag rather than silently merging
        return False, round(confidence, 3), True
    return False, round(confidence, 3), False
