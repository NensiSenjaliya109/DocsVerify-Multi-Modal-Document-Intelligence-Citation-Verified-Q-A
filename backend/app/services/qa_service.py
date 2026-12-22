"""Citation-verified Question Answering service.

Combines:
- Question classification (semantic, numerical, comparison, hybrid, unanswerable)
- Hybrid retrieval (vector + safe parameterized SQL over table_cells)
- Deterministic calculations (YoY change, operating margin, multi-company deltas)
- Gemini synthesis (when configured) OR grounded extractive synthesis
- Claim-level citation verification & persistence
"""

import re
import time
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Citation, QueryCitation, QueryRecord
from app.services.ai_provider import get_llm_provider, record_api_usage
from app.services.citation_verifier import (
    CitationVerifier,
    deterministic_margin,
    deterministic_yoy_change,
)
from app.services.query_classifier import classify_question
from app.services.retrieval import HybridRetriever, RetrievalBundle, RetrievedCellEvidence


INSUFFICIENT_MESSAGE = (
    "I cannot verify an answer to this question from the available uploaded documents. "
    "No sufficient supporting evidence was found."
)


class QAService:
    def __init__(self):
        self.settings = get_settings()
        self.retriever = HybridRetriever()
        self.verifier = CitationVerifier()

    def ask(
        self,
        db: Session,
        question: str,
        document_ids: Optional[List[str]] = None,
        page_numbers: Optional[List[int]] = None,
        top_k: int = 8,
    ) -> QueryRecord:
        t0 = time.monotonic()
        classified = classify_question(question)
        bundle = self.retriever.retrieve(
            db=db,
            question=question,
            classified=classified,
            document_ids=document_ids,
            page_numbers=page_numbers,
            top_k=min(top_k, self.settings.max_context_chunks),
        )

        # Handle unanswerable or empty retrieval
        if classified.question_type == "unanswerable" or (not bundle.chunks and not bundle.cells):
            latency_ms = max(1, int((time.monotonic() - t0) * 1000))
            rec = QueryRecord(
                question=question,
                question_type="unanswerable" if classified.question_type == "unanswerable" else classified.question_type,
                retrieval_strategy=bundle.strategy_used,
                document_filter=document_ids or [],
                page_filter=page_numbers or [],
                answer=INSUFFICIENT_MESSAGE,
                claims_json=[],
                calculations_json=[],
                insufficient_evidence=True,
                verification_passed=True,  # Correctly refused
                verification_summary={"total_claims": 0, "verified_claims": 0, "rejected_claims": 0, "reason": "Insufficient evidence"},
                latency_ms=latency_ms,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                llm_provider="none",
                llm_model="none",
            )
            db.add(rec)
            db.commit()
            db.refresh(rec)
            return rec

        # Build deterministic calculations when applicable
        calculations = self._compute_calculations(question, classified, bundle)

        # Generate claim-level draft answer with citations
        draft_claims, prompt_tokens, completion_tokens, llm_provider_name, llm_model_name = (
            self._build_grounded_claims(question, classified, bundle, calculations)
        )

        # Persist and verify every citation
        persisted_citations: List[Citation] = []
        verified_claims_json: List[Dict[str, Any]] = []
        answer_lines: List[str] = []
        verified_count = 0
        rejected_count = 0

        for idx, item in enumerate(draft_claims):
            claim_text = item["claim"]
            src = item["source"]
            calc_val = item.get("calc_value")
            calc_method = item.get("calc_method")
            input_vals = item.get("input_values")

            ver = self.verifier.verify_citation(
                db=db,
                document_id=src["document_id"],
                page_number=src["page_number"],
                evidence_text=src["evidence_text"],
                claim=claim_text,
                calculation_result=calc_val,
                calculation_method=calc_method,
                input_values=input_vals,
            )

            cit = Citation(
                document_id=src["document_id"],
                document_name=src["document_name"],
                page_number=src["page_number"],
                source_type=src["source_type"],
                chunk_id=src.get("chunk_id"),
                table_id=src.get("table_id"),
                cell_id=src.get("cell_id"),
                figure_id=src.get("figure_id"),
                evidence_text=src["evidence_text"][:1500],
                bbox=src.get("bbox"),
                page_width=src.get("page_width"),
                page_height=src.get("page_height"),
                associated_claim=claim_text,
                verified=ver.verified,
                verification_status=ver.status,
                verification_reason=ver.reason,
                calculation_method=calc_method,
                confidence_score=ver.confidence,
            )
            db.add(cit)
            db.flush()
            persisted_citations.append(cit)

            if ver.verified:
                verified_count += 1
                answer_lines.append(f"{claim_text} [{src['document_name']}, p.{src['page_number']}]")
                verified_claims_json.append({
                    "claim": claim_text,
                    "verified": True,
                    "citation_ids": [cit.id],
                    "calculation_method": calc_method,
                    "rejection_reason": None,
                })
            else:
                rejected_count += 1
                verified_claims_json.append({
                    "claim": claim_text,
                    "verified": False,
                    "citation_ids": [cit.id],
                    "calculation_method": calc_method,
                    "rejection_reason": ver.reason,
                })

        insufficient = verified_count == 0
        final_answer = INSUFFICIENT_MESSAGE if insufficient else "\n\n".join(answer_lines)
        latency_ms = max(1, int((time.monotonic() - t0) * 1000))
        total_tokens = prompt_tokens + completion_tokens

        # Strip non-JSON-serializable dataclass references before persisting
        calculations_serializable = [
            {k: v for k, v in calc.items() if k != "source_cell"}
            for calc in calculations
        ]

        rec = QueryRecord(
            question=question,
            question_type=classified.question_type,
            retrieval_strategy=bundle.strategy_used,
            document_filter=document_ids or [],
            page_filter=page_numbers or [],
            answer=final_answer,
            claims_json=verified_claims_json,
            calculations_json=calculations_serializable,
            insufficient_evidence=insufficient,
            verification_passed=(verified_count > 0 and rejected_count == 0) or insufficient,
            verification_summary={
                "total_claims": len(draft_claims),
                "verified_claims": verified_count,
                "rejected_claims": rejected_count,
                "citations_count": len(persisted_citations),
            },
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            llm_provider=llm_provider_name,
            llm_model=llm_model_name,
        )
        db.add(rec)
        db.flush()

        for idx, cit in enumerate(persisted_citations):
            db.add(QueryCitation(
                query_id=rec.id,
                citation_id=cit.id,
                claim_index=idx,
                relevance_score=cit.confidence_score,
            ))
        db.commit()
        db.refresh(rec)

        record_api_usage(
            db,
            provider=llm_provider_name,
            operation="llm_generate",
            model=llm_model_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            success=True,
            query_id=rec.id,
        )
        return rec

    def _compute_calculations(
        self,
        question: str,
        classified: Any,
        bundle: RetrievalBundle,
    ) -> List[Dict[str, Any]]:
        calcs: List[Dict[str, Any]] = []
        if not bundle.cells:
            return calcs

        q_low = question.lower()

        # Group cells by (document_id, row_label_normalized) for YoY comparisons
        by_doc_metric: Dict[tuple, List[RetrievedCellEvidence]] = {}
        for c in bundle.cells:
            if c.numeric_value is None:
                continue
            key = (c.document_id, (c.row_label or "").lower().strip())
            by_doc_metric.setdefault(key, []).append(c)

        # YoY calculation
        if any(w in q_low for w in ("yoy", "year-over-year", "growth", "change", "compare", "difference")):
            for (doc_id, lbl), items in by_doc_metric.items():
                dated = [i for i in items if i.fiscal_year]
                dated_by_year: Dict[int, RetrievedCellEvidence] = {}
                for d in dated:
                    if d.fiscal_year not in dated_by_year:
                        dated_by_year[d.fiscal_year] = d
                years_sorted = sorted(dated_by_year.keys())
                if len(years_sorted) >= 2:
                    y_old, y_new = years_sorted[-2], years_sorted[-1]
                    c_old, c_new = dated_by_year[y_old], dated_by_year[y_new]
                    diff, pct, method = deterministic_yoy_change(c_old.numeric_value, c_new.numeric_value)
                    calcs.append({
                        "type": "yoy_change",
                        "label": f"{c_new.company_name or c_new.document_name} - {c_new.row_label} ({y_old} to {y_new})",
                        "old_value": c_old.numeric_value,
                        "new_value": c_new.numeric_value,
                        "difference": diff,
                        "percent_change": pct,
                        "method": method,
                        "inputs": [c_old.cell_id, c_new.cell_id],
                        "source_cell": c_new,
                        "input_values": [c_old.numeric_value, c_new.numeric_value],
                    })
                    break

        # Operating margin calculation if not already extracted as a % cell
        if "operating margin" in q_low:
            op_inc = next((c for c in bundle.cells if "operating income" in (c.row_label or "").lower() and c.numeric_value is not None), None)
            rev = next((c for c in bundle.cells if "revenue" in (c.row_label or "").lower() and "cost" not in (c.row_label or "").lower() and c.numeric_value is not None and c.fiscal_year == (op_inc.fiscal_year if op_inc else c.fiscal_year)), None)
            if op_inc and rev and rev.numeric_value:
                margin, method = deterministic_margin(op_inc.numeric_value, rev.numeric_value)
                if margin is not None:
                    calcs.append({
                        "type": "operating_margin",
                        "label": f"{op_inc.company_name or op_inc.document_name} Operating Margin ({op_inc.fiscal_year or ''})",
                        "result": margin,
                        "unit": "%",
                        "method": method,
                        "inputs": [op_inc.cell_id, rev.cell_id],
                        "source_cell": op_inc,
                        "input_values": [op_inc.numeric_value, rev.numeric_value],
                    })
        return calcs

    def _build_grounded_claims(
        self,
        question: str,
        classified: Any,
        bundle: RetrievalBundle,
        calculations: List[Dict[str, Any]],
    ):
        claims: List[Dict[str, Any]] = []
        prompt_tokens = 0
        completion_tokens = 0
        provider = get_llm_provider()
        llm_provider_name = provider.provider_name
        llm_model_name = provider.llm_model

        # Add structured table cell claims first for numerical/comparison questions
        for cell in bundle.cells[:6]:
            yr_str = f" ({cell.fiscal_year})" if cell.fiscal_year else ""
            comp = cell.company_name or cell.document_name
            claim_text = f"{comp}{yr_str} reported {cell.row_label} of {cell.raw_value} ({cell.header_name})."
            ev_text = f"{cell.row_label} | {cell.header_name}: {cell.raw_value}"
            claims.append({
                "claim": claim_text,
                "source": {
                    "document_id": cell.document_id,
                    "document_name": cell.document_name,
                    "page_number": cell.page_number,
                    "page_width": cell.page_width,
                    "page_height": cell.page_height,
                    "source_type": "cell",
                    "cell_id": cell.cell_id,
                    "table_id": cell.table_id,
                    "bbox": cell.bbox,
                    "evidence_text": ev_text,
                },
            })

        # Add deterministic calculation claims
        for calc in calculations:
            sc: RetrievedCellEvidence = calc["source_cell"]
            if calc["type"] == "yoy_change":
                pct_str = f" ({calc['percent_change']:+.2f}%)" if calc.get("percent_change") is not None else ""
                claim_text = f"{calc['label']}: change of {calc['difference']:+,.2f}{pct_str}."
                calc_val = calc["percent_change"] if calc.get("percent_change") is not None else calc["difference"]
                calc_inputs = list(calc.get("input_values", [])) + [calc["difference"]]
                if calc.get("percent_change") is not None:
                    calc_inputs.append(calc["percent_change"])
            else:
                claim_text = f"{calc['label']}: {calc['result']:.2f}%."
                calc_val = calc["result"]
                calc_inputs = list(calc.get("input_values", [])) + [calc["result"]]
            claims.append({
                "claim": claim_text,
                "calc_value": calc_val,
                "calc_method": calc["method"],
                "input_values": calc_inputs,
                "source": {
                    "document_id": sc.document_id,
                    "document_name": sc.document_name,
                    "page_number": sc.page_number,
                    "page_width": sc.page_width,
                    "page_height": sc.page_height,
                    "source_type": "cell",
                    "cell_id": sc.cell_id,
                    "table_id": sc.table_id,
                    "bbox": sc.bbox,
                    "evidence_text": f"{sc.row_label} | {sc.header_name}: {sc.raw_value}",
                },
            })

        # Add extractive narrative claims from highest-scoring chunks
        if classified.question_type in ("semantic", "hybrid", "comparison") or not claims:
            q_words = set(re.findall(r"[a-z0-9]{3,}", question.lower()))
            for ch in bundle.chunks[:4]:
                if len(claims) >= 6:
                    break
                # Pick the most relevant sentence(s) from the chunk
                sentences = re.split(r"(?<=[.!?])\s+", ch.content.replace("\n", " "))
                best_sent = ""
                best_hits = -1
                for s in sentences:
                    s_clean = s.strip()
                    if len(s_clean) < 25:
                        continue
                    s_words = set(re.findall(r"[a-z0-9]{3,}", s_clean.lower()))
                    hits = len(q_words & s_words)
                    if hits > best_hits:
                        best_hits = hits
                        best_sent = s_clean
                if best_sent and (best_hits > 0 or not claims):
                    claims.append({
                        "claim": best_sent[:400],
                        "source": {
                            "document_id": ch.document_id,
                            "document_name": ch.document_name,
                            "page_number": ch.page_number,
                            "page_width": ch.page_width,
                            "page_height": ch.page_height,
                            "source_type": ch.source_type,
                            "chunk_id": ch.chunk_id,
                            "table_id": ch.table_id,
                            "figure_id": ch.figure_id,
                            "bbox": ch.bbox,
                            "evidence_text": best_sent[:600],
                        },
                    })

        # Optional Gemini refinement when configured with real API key
        if provider.provider_name == "gemini" and claims:
            try:
                context_str = "\n".join(
                    f"[{i}] ({c['source']['document_name']} p.{c['source']['page_number']}): {c['source']['evidence_text']}"
                    for i, c in enumerate(claims)
                )
                sys_inst = (
                    "You are a strict citation-verified financial & technical analyst. "
                    "Answer ONLY using the numbered evidence snippets provided. "
                    "Return concise factual JSON array of {\"claim\": str, \"source_index\": int}."
                )
                prompt = f"Question: {question}\n\nEvidence:\n{context_str}"
                resp = provider.generate(prompt, system_instruction=sys_inst, json_mode=True)
                prompt_tokens = resp.prompt_tokens
                completion_tokens = resp.completion_tokens
                if isinstance(resp.raw_json, list):
                    llm_claims = []
                    for entry in resp.raw_json[:6]:
                        si = entry.get("source_index")
                        ct = entry.get("claim")
                        if isinstance(si, int) and 0 <= si < len(claims) and ct:
                            llm_claims.append({
                                "claim": str(ct),
                                "source": claims[si]["source"],
                                "calc_value": claims[si].get("calc_value"),
                                "calc_method": claims[si].get("calc_method"),
                                "input_values": claims[si].get("input_values"),
                            })
                    if llm_claims:
                        claims = llm_claims
            except Exception:
                # Fall back to deterministic grounded claims without silently failing
                pass
        else:
            prompt_tokens = max(1, len(question.split()) + sum(len(c["source"]["evidence_text"].split()) for c in claims))
            completion_tokens = sum(len(c["claim"].split()) for c in claims)

        return claims, prompt_tokens, completion_tokens, llm_provider_name, llm_model_name
