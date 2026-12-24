"""Hybrid retrieval engine combining vector search and safe, parameterized SQL over table_cells.

SECURITY: Never executes arbitrary LLM-generated SQL. All SQL queries are strictly
read-only, ORM-parameterized, and filtered by allowed document/page metadata.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.logging_config import get_logger
from app.models import (
    Document,
    DocumentChunk,
    DocumentPage,
    ExtractedTable,
    HAS_PGVECTOR,
    TableCell,
)
from app.services.ai_provider import cosine_similarity, get_embedding_provider
from app.services.query_classifier import ClassifiedQuery

logger = get_logger(__name__)

SUMMARY_INTENT_RE = re.compile(
    r"\b(summarize|summary|overview|key details|key points|highlights|about this document|main takeaways|main points)\b",
    re.IGNORECASE,
)


STOPWORDS = {
    "what", "was", "were", "the", "for", "and", "with", "from", "that", "this", "are", "is",
    "in", "on", "of", "to", "a", "an", "by", "as", "at", "about", "how", "much", "many",
    "did", "does", "do", "compare", "between", "across", "tell", "me", "give", "list",
}


@dataclass
class RetrievedChunkEvidence:
    chunk_id: str
    document_id: str
    document_name: str
    company_name: Optional[str]
    fiscal_year: Optional[int]
    page_number: int
    page_width: float
    page_height: float
    source_type: str  # text | table | figure
    content: str
    bbox: Optional[List[float]]
    table_id: Optional[str]
    figure_id: Optional[str]
    score: float
    confidence_score: Optional[float]


@dataclass
class RetrievedCellEvidence:
    cell_id: str
    table_id: str
    document_id: str
    document_name: str
    company_name: Optional[str]
    page_number: int
    page_width: float
    page_height: float
    table_title: Optional[str]
    row_label: str
    header_name: str
    raw_value: str
    numeric_value: Optional[float]
    unit: Optional[str]
    fiscal_year: Optional[int]
    bbox: Optional[List[float]]
    score: float


@dataclass
class RetrievalBundle:
    chunks: List[RetrievedChunkEvidence] = field(default_factory=list)
    cells: List[RetrievedCellEvidence] = field(default_factory=list)
    strategy_used: str = "vector"


def _keywords(text: str) -> List[str]:
    toks = re.findall(r"[a-z0-9&]+", (text or "").lower())
    return [t for t in toks if len(t) >= 2 and t not in STOPWORDS]


def _lexical_overlap_score(query_kw: List[str], content_low: str) -> float:
    if not query_kw or not content_low:
        return 0.0
    hits = sum(1 for kw in query_kw if kw in content_low)
    return hits / len(query_kw)


class HybridRetriever:
    def retrieve(
        self,
        db: Session,
        question: str,
        classified: ClassifiedQuery,
        document_ids: Optional[List[str]] = None,
        page_numbers: Optional[List[int]] = None,
        top_k: int = 8,
    ) -> RetrievalBundle:
        if classified.retrieval_strategy == "none":
            return RetrievalBundle(strategy_used="none")

        doc_map: Dict[str, Document] = {
            d.id: d
            for d in db.query(Document)
            .filter(Document.status.in_(["completed", "completed_with_warnings"]))
            .all()
        }
        if document_ids:
            allowed_ids = [did for did in document_ids if did in doc_map]
        else:
            allowed_ids = list(doc_map.keys())

        if not allowed_ids:
            return RetrievalBundle(strategy_used=classified.retrieval_strategy)

        # Restrict to company names mentioned in question if user didn't pass explicit filter
        if not document_ids:
            q_low = question.lower()
            matched_company_docs = [
                d.id
                for d in doc_map.values()
                if d.company_name and d.company_name.lower() in q_low
            ]
            # Also match distinctive first token (len >= 5) for short references like "Apex" or "NovaSoft"
            if not matched_company_docs:
                for d in doc_map.values():
                    if not d.company_name:
                        continue
                    tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", d.company_name) if len(t) >= 5]
                    if tokens and re.search(rf"\b{re.escape(tokens[0])}\b", q_low):
                        matched_company_docs.append(d.id)
            if matched_company_docs:
                allowed_ids = matched_company_docs
            else:
                # Guard against unknown-company trap questions (e.g., "QuantumHelix Corp total revenue")
                unknown_company_match = re.search(
                    r"\b([A-Z][a-zA-Z0-9]{2,}(?:\s+[A-Z][a-zA-Z0-9]{1,}){0,2}\s+(?:Corp|Inc|Ltd|LLC|Technologies|Systems|Energy|Devices|Logistics|Holdings|Group|Motors|Bank)\.?)\b",
                    question,
                )
                if unknown_company_match:
                    known_names = [
                        (d.company_name or "").lower()
                        for d in doc_map.values()
                        if d.company_name
                    ]
                    asked_name = unknown_company_match.group(1).lower()
                    if not any(kn and (kn in asked_name or asked_name.split()[0] in kn) for kn in known_names):
                        return RetrievalBundle(strategy_used=classified.retrieval_strategy)

        page_dims: Dict[Tuple[str, int], Tuple[float, float]] = {}
        pages_q = db.query(DocumentPage).filter(DocumentPage.document_id.in_(allowed_ids)).all()
        for pg in pages_q:
            page_dims[(pg.document_id, pg.page_number)] = (pg.width or 612.0, pg.height or 792.0)

        chunks: List[RetrievedChunkEvidence] = []
        cells: List[RetrievedCellEvidence] = []

        if classified.retrieval_strategy in ("vector", "hybrid"):
            chunks = self._vector_retrieve(
                db, question, allowed_ids, page_numbers, doc_map, page_dims, top_k=top_k
            )

        if classified.retrieval_strategy in ("sql", "hybrid"):
            cells = self._sql_retrieve_cells(
                db, question, classified, allowed_ids, page_numbers, doc_map, page_dims, limit=24
            )

        return RetrievalBundle(
            chunks=chunks,
            cells=cells,
            strategy_used=classified.retrieval_strategy,
        )

    def _vector_retrieve(
        self,
        db: Session,
        question: str,
        allowed_ids: List[str],
        page_numbers: Optional[List[int]],
        doc_map: Dict[str, Document],
        page_dims: Dict[Tuple[str, int], Tuple[float, float]],
        top_k: int = 8,
    ) -> List[RetrievedChunkEvidence]:
        q_vec: Optional[List[float]] = None
        try:
            emb_provider = get_embedding_provider()
            emb_resp = emb_provider.embed([question])
            if emb_resp.vectors:
                q_vec = emb_resp.vectors[0]
        except Exception as exc:
            # Graceful query-time degradation: keep Q&A alive using lexical search
            # without storing or mixing incompatible embeddings.
            logger.warning("embedding_query_fallback", error=str(exc))

        q_kw = _keywords(question)

        query = db.query(DocumentChunk).filter(DocumentChunk.document_id.in_(allowed_ids))
        if page_numbers:
            query = query.filter(DocumentChunk.page_number.in_(page_numbers))

        # On PostgreSQL with pgvector, use HNSW cosine distance ordering in SQL for bounded latency
        bind = db.get_bind()
        is_pg_vector = bool(bind is not None and bind.dialect.name == "postgresql" and HAS_PGVECTOR)
        candidates: List[DocumentChunk]
        if is_pg_vector and q_vec is not None and hasattr(DocumentChunk.embedding, "cosine_distance"):
            try:
                candidates = (
                    query.filter(DocumentChunk.embedding.isnot(None))
                    .order_by(DocumentChunk.embedding.cosine_distance(q_vec))
                    .limit(max(top_k * 5, 40))
                    .all()
                )
            except Exception as exc:
                logger.warning("pgvector_cosine_order_fallback", error=str(exc))
                db.rollback()
                candidates = query.all()
        else:
            candidates = query.all()

        scored: List[Tuple[float, DocumentChunk]] = []
        for ch in candidates:
            # Skip mixing vectors of incompatible dimensions
            vec_score = 0.0
            if q_vec is not None and ch.embedding and len(ch.embedding) == len(q_vec):
                vec_score = max(0.0, cosine_similarity(q_vec, ch.embedding))
            lex_score = _lexical_overlap_score(q_kw, (ch.normalized_content or ch.content or "").lower())
            # Hybrid lexical + dense score improves recall; when embedding API is unavailable, use lexical only
            combined = (0.60 * vec_score + 0.40 * lex_score) if q_vec is not None else lex_score
            if combined > 0.08:
                scored.append((combined, ch))

        scored.sort(key=lambda x: x[0], reverse=True)

        # Fallback for broad document-summary prompts (e.g. "Summarize the key details of this document")
        # whose meta-words may not appear literally inside the document text in offline/lexical mode.
        if not scored and candidates and SUMMARY_INTENT_RE.search(question or ""):
            ordered = sorted(
                candidates,
                key=lambda c: (0 if c.source_type == "text" else 1, c.page_number, c.chunk_index),
            )
            scored = [(0.5, ch) for ch in ordered[:top_k]]

        results: List[RetrievedChunkEvidence] = []
        for score, ch in scored[:top_k]:
            doc = doc_map[ch.document_id]
            pw, ph = page_dims.get((ch.document_id, ch.page_number), (612.0, 792.0))
            results.append(RetrievedChunkEvidence(
                chunk_id=ch.id,
                document_id=ch.document_id,
                document_name=doc.original_filename,
                company_name=doc.company_name,
                fiscal_year=doc.fiscal_year,
                page_number=ch.page_number,
                page_width=pw,
                page_height=ph,
                source_type=ch.source_type,
                content=ch.content,
                bbox=ch.bbox,
                table_id=ch.table_id,
                figure_id=ch.figure_id,
                score=round(score, 4),
                confidence_score=ch.confidence_score,
            ))
        return results

    def _sql_retrieve_cells(
        self,
        db: Session,
        question: str,
        classified: ClassifiedQuery,
        allowed_ids: List[str],
        page_numbers: Optional[List[int]],
        doc_map: Dict[str, Document],
        page_dims: Dict[Tuple[str, int], Tuple[float, float]],
        limit: int = 24,
    ) -> List[RetrievedCellEvidence]:
        """Safe, parameterized ORM SQL retrieval over extracted table_cells."""
        q_kw = _keywords(question)
        metric_terms: List[str] = []
        mapping = {
            "revenue": ["revenue", "sales"],
            "r&d": ["research", "r&d", "development"],
            "operating_income": ["operating income", "operating profit"],
            "operating_margin": ["operating margin"],
            "operating_expenses": ["operating expense", "operating cost", "opex"],
            "gross_margin": ["gross margin"],
            "gross_profit": ["gross profit"],
            "net_income": ["net income", "net profit"],
            "cost_of_revenue": ["cost of revenue", "cost of sales"],
            "cash": ["cash"],
            "debt": ["debt"],
            "market_cap": ["market cap", "capitalization", "mkt_cap"],
            "return": ["return", "ret"],
            "cik": ["cik"],
            "sic": ["sic"],
        }
        for m in classified.metrics:
            metric_terms.extend(mapping.get(m, [m]))
        search_terms = list(dict.fromkeys(metric_terms + [k for k in q_kw if len(k) >= 3]))

        query = db.query(TableCell).filter(TableCell.document_id.in_(allowed_ids))
        if page_numbers:
            query = query.filter(TableCell.page_number.in_(page_numbers))
        if classified.years:
            # Allow cells matching requested years OR cells with null year (e.g. row labels)
            query = query.filter(
                or_(TableCell.fiscal_year.in_(classified.years), TableCell.fiscal_year.is_(None))
            )

        # Restrict to numeric or non-empty cells matching row_label / header_name
        if search_terms:
            like_clauses = []
            for term in search_terms[:10]:
                pattern = f"%{term}%"
                like_clauses.append(TableCell.row_label.ilike(pattern))
                like_clauses.append(TableCell.header_name.ilike(pattern))
            query = query.filter(or_(*like_clauses))

        # Deterministic ordering before limit ensures predictable results as documents grow
        cells_raw = (
            query.filter(TableCell.numeric_value.isnot(None))
            .order_by(TableCell.fiscal_year.desc().nullslast(), TableCell.page_number.asc(), TableCell.row_index.asc())
            .limit(max(limit * 8, 120))
            .all()
        )
        tbl_titles: Dict[str, Optional[str]] = {
            t.id: t.title
            for t in db.query(ExtractedTable.id, ExtractedTable.title)
            .filter(ExtractedTable.document_id.in_(allowed_ids))
            .all()
        }

        scored: List[Tuple[float, TableCell]] = []
        for cell in cells_raw:
            lbl = (cell.row_label or "").lower()
            hdr = (cell.header_name or "").lower()
            score = 0.0
            for mt in metric_terms:
                if mt in lbl:
                    score += 3.0
                if mt in hdr:
                    score += 1.0
            for kw in q_kw:
                if kw in lbl:
                    score += 0.8
                if kw in hdr:
                    score += 0.4
            if classified.years and cell.fiscal_year in classified.years:
                score += 1.5
            if score > 0.4:
                scored.append((score, cell))

        scored.sort(key=lambda x: (x[0], x[1].fiscal_year or 0), reverse=True)
        results: List[RetrievedCellEvidence] = []
        for score, c in scored[:limit]:
            doc = doc_map[c.document_id]
            pw, ph = page_dims.get((c.document_id, c.page_number), (612.0, 792.0))
            results.append(RetrievedCellEvidence(
                cell_id=c.id,
                table_id=c.table_id,
                document_id=c.document_id,
                document_name=doc.original_filename,
                company_name=doc.company_name,
                page_number=c.page_number,
                page_width=pw,
                page_height=ph,
                table_title=tbl_titles.get(c.table_id),
                row_label=c.row_label or "",
                header_name=c.header_name or "",
                raw_value=c.raw_value,
                numeric_value=c.numeric_value,
                unit=c.unit,
                fiscal_year=c.fiscal_year,
                bbox=c.bbox,
                score=round(score, 3),
            ))
        return results
