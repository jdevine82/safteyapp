from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from .models import Job, JobAllocation, User


def is_super(u: User) -> bool:
    return u.role in ("supervisor", "admin")


def can_see_job(db: DbSession, user: User, job: Job) -> bool:
    if is_super(user):
        return True
    if job.queue_user_id == user.id:
        return True
    return db.scalar(select(JobAllocation.id).where(JobAllocation.job_id == job.id,
                                                    JobAllocation.user_id == user.id)) is not None


def job_or_404(db: DbSession, user: User, job_id: int | None) -> Job | None:
    if job_id is None:
        return None
    job = db.get(Job, job_id)
    if not job or not can_see_job(db, user, job):
        raise HTTPException(404, "Job not found.")
    return job
