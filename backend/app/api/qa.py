"""Citation-verified Question Answering API endpoints."""

from typing import List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import SessionLocal, get_db
from app.models import Citation, QueryCitation, QueryRecord
from app.schemas import AskRequest, AskResponse, CitationResponse, ClaimItem
from app.security import verify_api_key
from app.services.qa_service import QAService

router = APIRouter(prefix="/qa", tags=["Question Answering"], dependencies=[Depends(verify_api_key)])


def _serialize_query(rec: QueryRecord, db: Session) -> AskResponse:
    qcs = (
        db.query(QueryCitation)
        .filter_by(query_id=rec.id)
        .order_by(QueryCitation.claim_index)
        .all()
    )
    citations: List[CitationResponse] = []
    for qc in qcs:
        cit = db.query(Citation).filter_by(id=qc.citation_id).first()
        if cit:
            citations.append(CitationResponse.model_validate(cit))

    calcs_clean = []
    for c in rec.calculations_json or []:
        c_copy = {k: v for k, v in c.items() if k != "source_cell"}
        calcs_clean.append(c_copy)

    return AskResponse(
        query_id=rec.id,
        question=rec.question,
        question_type=rec.question_type,
        retrieval_strategy=rec.retrieval_strategy,
        answer=rec.answer,
        insufficient_evidence=rec.insufficient_evidence,
        verification_passed=rec.verification_passed,
        verification_summary=rec.verification_summary or {},
        claims=[ClaimItem(**cl) for cl in (rec.claims_json or [])],
        calculations=calcs_clean,
        citations=citations,
        latency_ms=rec.latency_ms,
        prompt_tokens=rec.prompt_tokens,
        completion_tokens=rec.completion_tokens,
        total_tokens=rec.total_tokens,
        llm_provider=rec.llm_provider,
        llm_model=rec.llm_model,
    )


@router.post("/ask", response_model=AskResponse)
def ask_question(payload: AskRequest, db: Session = Depends(get_db)):
    qa = QAService()
    rec = qa.ask(
        db=db,
        question=payload.question,
        document_ids=payload.document_ids,
        page_numbers=payload.page_numbers,
        top_k=payload.top_k,
    )
    return _serialize_query(rec, db)


@router.post("/ask/stream")
def ask_question_stream(payload: AskRequest):
    """Stream Q&A status, answer chunks, calculations, and verified citations via SSE."""
    def event_generator():
        db = SessionLocal()
        try:
            qa = QAService()
            yield from qa.ask_stream(
                db=db,
                question=payload.question,
                document_ids=payload.document_ids,
                page_numbers=payload.page_numbers,
                top_k=payload.top_k,
            )
        finally:
            db.close()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/history", response_model=List[AskResponse])
def get_qa_history(limit: int = 20, db: Session = Depends(get_db)):
    recs = (
        db.query(QueryRecord)
        .order_by(QueryRecord.created_at.desc())
        .limit(min(limit, 100))
        .all()
    )
    return [_serialize_query(r, db) for r in recs]


@router.get("/{query_id}", response_model=AskResponse)
def get_query_detail(query_id: str, db: Session = Depends(get_db)):
    rec = db.query(QueryRecord).filter_by(id=query_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Query not found.")
    return _serialize_query(rec, db)
