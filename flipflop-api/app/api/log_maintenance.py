"""Operator controls for the hourly local log maintenance job."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import require_operator
from app.services.log_maintenance import last_run, run_log_maintenance

router = APIRouter(prefix="/ops/log-maintenance", tags=["ops"])

JOB_ID = "log_maintenance"


class RunRequest(BaseModel):
    apply: bool = Field(default=True, description="False lists the files without trimming them")
    max_mb: int = Field(default=50, ge=1, le=10_000)
    keep_mb: int = Field(default=5, ge=1, le=10_000)


def _scheduler():
    from app.workers.scheduler import get_scheduler
    return get_scheduler()


def _job_state() -> dict:
    job = _scheduler().get_job(JOB_ID)
    if job is None:
        return {"registered": False, "paused": None, "next_run_at": None}
    return {
        "registered": True,
        "paused": job.next_run_time is None,
        "next_run_at": job.next_run_time.isoformat() if job.next_run_time else None,
    }


@router.get("/status", dependencies=[Depends(require_operator)])
def status() -> dict:
    return {"job": _job_state(), "last_run": last_run()}


@router.post("/run", dependencies=[Depends(require_operator)])
def run_now(body: RunRequest) -> dict:
    return run_log_maintenance(max_mb=body.max_mb, keep_mb=body.keep_mb, apply=body.apply)


@router.post("/pause", dependencies=[Depends(require_operator)])
def pause() -> dict:
    if _scheduler().get_job(JOB_ID) is None:
        raise HTTPException(status_code=404, detail="log maintenance job is not registered")
    _scheduler().pause_job(JOB_ID)
    return {"job": _job_state()}


@router.post("/resume", dependencies=[Depends(require_operator)])
def resume() -> dict:
    if _scheduler().get_job(JOB_ID) is None:
        raise HTTPException(status_code=404, detail="log maintenance job is not registered")
    _scheduler().resume_job(JOB_ID)
    return {"job": _job_state()}
