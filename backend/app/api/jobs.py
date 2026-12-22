"""Ingestion job & checkpoint inspection endpoints."""

from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import IngestionJob, ProcessingCheckpoint
from app.schemas import CheckpointSchema, IngestionJobSchema
from app.security import verify_api_key

router = APIRouter(prefix="/jobs", tags=["Jobs & Checkpoints"], dependencies=[Depends(verify_api_key)])


@router.get("", response_model=List[IngestionJobSchema])
def list_jobs(limit: int = 50, db: Session = Depends(get_db)):
    jobs = db.query(IngestionJob).order_by(IngestionJob.created_at.desc()).limit(min(limit, 200)).all()
    return [IngestionJobSchema.model_validate(j) for j in jobs]


@router.get("/{job_id}", response_model=IngestionJobSchema)
def get_job(job_id: str, db: Session = Depends(get_db)):
    job = db.query(IngestionJob).filter_by(id=job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return IngestionJobSchema.model_validate(job)


@router.get("/{job_id}/checkpoints", response_model=List[CheckpointSchema])
def get_job_checkpoints(job_id: str, db: Session = Depends(get_db)):
    cps = (
        db.query(ProcessingCheckpoint)
        .filter_by(job_id=job_id)
        .order_by(ProcessingCheckpoint.page_number, ProcessingCheckpoint.stage)
        .all()
    )
    return [CheckpointSchema.model_validate(c) for c in cps]
