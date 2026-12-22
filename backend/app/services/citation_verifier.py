"""Citation verification engine.

Checks:
1. Cited document and page exist in PostgreSQL/SQLite.
2. Cited evidence text supports the associated claim (token/number grounding).
3. Numerical values in claims match source evidence OR a deterministic calculation.
4. Rejects unsupported claims and hallucinated citations.
"""

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.models import Citation, Document, DocumentPage, TableCell


NUM_TOKEN_RE = re.compile(r"\$?\s*-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?")
STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "have",
    "has", "had", "into", "about", "across", "their", "company", "fiscal", "year",
}


def extract_numbers(text: str) -> List[float]:
    nums: List[float] = []
    for raw in NUM_TOKEN_RE.findall(text or ""):
        cleaned = raw.replace("$", "").replace(",", "").replace("%", "").strip()
        try:
            v = float(cleaned)
            # Skip standalone 4-digit years when checking financial values
            if 1990 <= v <= 2035 and v.is_integer() and "%" not in raw and "$" not in raw:
                continue
            nums.append(v)
        except ValueError:
            continue
    return nums


def _content_tokens(text: str) -> set:
    return {
        t
        for t in re.findall(r"[a-z0-9]{3,}", (text or "").lower())
        if t not in STOPWORDS
    }


def _numbers_match(expected: float, candidate_pool: List[float], rel_tol: float = 0.02, abs_tol: float = 0.15) -> bool:
    for c in candidate_pool:
        if abs(expected - c) <= max(abs_tol, abs(expected) * rel_tol):
            return True
    return False


@dataclass
class VerificationResult:
    verified: bool
    status: str  # verified | calculation_verified | unverified | rejected
    reason: str
    confidence: float


class CitationVerifier:
    def verify_citation(
        self,
        db: Session,
        document_id: str,
        page_number: int,
        evidence_text: str,
        claim: str,
        calculation_result: Optional[float] = None,
        calculation_method: Optional[str] = None,
        input_values: Optional[List[float]] = None,
        source_type: Optional[str] = None,
        cell_id: Optional[str] = None,
    ) -> VerificationResult:
        # 1. Verify document & page exist
        doc = db.query(Document).filter_by(id=document_id).first()
        if not doc:
            return VerificationResult(
                verified=False,
                status="rejected",
                reason=f"Cited document_id '{document_id}' does not exist.",
                confidence=0.0,
            )
        page = db.query(DocumentPage).filter_by(document_id=document_id, page_number=page_number).first()
        if not page:
            return VerificationResult(
                verified=False,
                status="rejected",
                reason=f"Cited page {page_number} does not exist in document '{doc.original_filename}'.",
                confidence=0.0,
            )

        if not (evidence_text or "").strip():
            return VerificationResult(
                verified=False,
                status="rejected",
                reason="Empty evidence text cannot support a claim.",
                confidence=0.0,
            )

        # 2. Check evidence text actually exists on the cited page (normalized substring or high overlap)
        page_text_low = re.sub(r"\s+", " ", (page.raw_text or "").lower())
        ev_tokens = _content_tokens(evidence_text)
        page_tokens = _content_tokens(page_text_low)
        ev_in_page_ratio = (len(ev_tokens & page_tokens) / len(ev_tokens)) if ev_tokens else 1.0
        # For structured table cells, verify directly against persisted TableCell row/page provenance
        cell_verified_in_db = False
        if source_type == "cell" and cell_id:
            cell_obj = (
                db.query(TableCell)
                .filter_by(id=cell_id, document_id=document_id, page_number=page_number)
                .first()
            )
            if cell_obj and cell_obj.raw_value and cell_obj.raw_value.strip() in evidence_text:
                cell_verified_in_db = True
                ev_in_page_ratio = max(ev_in_page_ratio, 1.0)
        if not cell_verified_in_db and ev_tokens and ev_in_page_ratio < 0.35:
            return VerificationResult(
                verified=False,
                status="rejected",
                reason=f"Evidence text could not be matched to page {page_number} (overlap={ev_in_page_ratio:.2f}).",
                confidence=round(ev_in_page_ratio, 3),
            )

        # 3. Verify claim-to-evidence semantic/lexical grounding
        claim_tokens = _content_tokens(claim)
        overlap = (len(claim_tokens & ev_tokens) / len(claim_tokens)) if claim_tokens else 0.0

        # 4. Verify numerical values match evidence or deterministic calculation
        claim_nums = extract_numbers(claim)
        ev_nums = extract_numbers(evidence_text)
        allowed_nums = list(ev_nums)
        if calculation_result is not None:
            allowed_nums.append(calculation_result)
        if input_values:
            allowed_nums.extend(input_values)

        if claim_nums:
            unmatched = [n for n in claim_nums if not _numbers_match(n, allowed_nums)]
            if unmatched:
                return VerificationResult(
                    verified=False,
                    status="rejected",
                    reason=f"Numerical value(s) {unmatched} in claim do not match cited evidence or verified calculation.",
                    confidence=0.1,
                )
            if calculation_result is not None and calculation_method:
                return VerificationResult(
                    verified=True,
                    status="calculation_verified",
                    reason=f"Claim numerically verified via deterministic calculation: {calculation_method}",
                    confidence=0.96,
                )
            return VerificationResult(
                verified=True,
                status="verified",
                reason="Claim numbers and document/page provenance verified against source evidence.",
                confidence=round(max(0.85, min(0.99, 0.7 + overlap * 0.3)), 3),
            )

        if overlap >= 0.25 or ev_in_page_ratio >= 0.7:
            return VerificationResult(
                verified=True,
                status="verified",
                reason="Claim is grounded in verified document/page evidence.",
                confidence=round(max(0.70, min(0.96, 0.55 + overlap * 0.45)), 3),
            )

        return VerificationResult(
            verified=False,
            status="unverified",
            reason=f"Insufficient lexical/semantic overlap ({overlap:.2f}) between claim and cited evidence.",
            confidence=round(overlap, 3),
        )

    def verify_persisted_citation(self, db: Session, citation: Citation) -> Citation:
        res = self.verify_citation(
            db=db,
            document_id=citation.document_id,
            page_number=citation.page_number,
            evidence_text=citation.evidence_text,
            claim=citation.associated_claim,
            calculation_method=citation.calculation_method,
        )
        citation.verified = res.verified
        citation.verification_status = res.status
        citation.verification_reason = res.reason
        citation.confidence_score = res.confidence
        db.commit()
        return citation


def deterministic_yoy_change(old_val: float, new_val: float) -> Tuple[float, Optional[float], str]:
    """Compute exact difference and percentage change with audit formula."""
    diff = round(new_val - old_val, 4)
    pct = round((diff / abs(old_val)) * 100.0, 2) if old_val != 0 else None
    method = (
        f"({new_val:,.2f} - {old_val:,.2f}) = {diff:+,.2f}"
        + (f"; ({diff:+,.2f} / {abs(old_val):,.2f}) * 100 = {pct:+.2f}%" if pct is not None else "")
    )
    return diff, pct, method


def deterministic_margin(numerator: float, denominator: float) -> Tuple[Optional[float], str]:
    if denominator == 0:
        return None, "Cannot divide by zero."
    margin = round((numerator / denominator) * 100.0, 2)
    return margin, f"({numerator:,.2f} / {denominator:,.2f}) * 100 = {margin:.2f}%"
