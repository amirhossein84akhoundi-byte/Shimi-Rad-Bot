"""Durable worker queue.

A job is a row in `jobs` naming a kind of work and the record it belongs to, with
attempts and a lease time. The worker claims one due job, runs it, and marks it
done or failed; a job left `running` by a killed worker past its lease returns to
the queue with one more attempt, and only after `MAX_ATTEMPTS` does it stay failed.
Queuing the same (kind, ref) twice is ignored while a job for it is still open.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Job

KINDS = ('broadcast', 'reminder')
LEASE = timedelta(minutes=10)
RETRY_DELAY = timedelta(minutes=1)
MAX_ATTEMPTS = 3
ERROR_LIMIT = 300


def enqueue(session, kind, ref_id, now=None):
    """Queue work once; an open job for the same record is kept."""
    if kind not in KINDS:
        raise ValueError('kind')
    now = now or datetime.now(timezone.utc)
    existing = session.scalar(select(Job).where(Job.kind == kind, Job.ref_id == ref_id, Job.status.in_(('queued', 'running'))))
    if existing is not None:
        return existing
    job = Job(kind=kind, ref_id=ref_id, status='queued', attempts=0, run_after=now, created_at=now)
    session.add(job)
    session.flush()
    return job


def release_expired(session, now=None, lease=LEASE):
    """Return jobs whose worker died mid-run to the queue, or fail them for good."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - lease
    released = failed = 0
    jobs = session.scalars(select(Job).where(Job.status == 'running', Job.started_at.is_not(None), Job.started_at <= cutoff)).all()
    for job in jobs:
        if job.attempts >= MAX_ATTEMPTS:
            job.status = 'failed'
            job.error = (job.error or 'اجرای کار نیمه‌کاره ماند')[:ERROR_LIMIT]
            job.finished_at = now
            failed += 1
        else:
            job.status = 'queued'
            job.started_at = None
            job.run_after = now
            released += 1
    session.flush()
    return {'released': released, 'failed': failed}


def claim(session, kind=None, now=None):
    """Take the oldest due job; PostgreSQL skips rows another worker holds."""
    now = now or datetime.now(timezone.utc)
    query = select(Job).where(Job.status == 'queued', Job.run_after <= now).order_by(Job.id).limit(1)
    if kind is not None:
        if kind not in KINDS:
            raise ValueError('kind')
        query = query.where(Job.kind == kind)
    if session.get_bind().dialect.name == 'postgresql':
        query = query.with_for_update(skip_locked=True)
    job = session.scalar(query)
    if job is None:
        return None
    job.status = 'running'
    job.started_at = now
    job.attempts += 1
    session.flush()
    return {'id': job.id, 'kind': job.kind, 'ref_id': job.ref_id, 'attempts': job.attempts}


def finish(session, job_id, ok, error=None, now=None):
    """Close a claimed job; a failure keeps its reason and asks for a retry while attempts remain."""
    now = now or datetime.now(timezone.utc)
    job = session.scalar(select(Job).where(Job.id == job_id, Job.status == 'running'))
    if job is None:
        return None
    if ok:
        job.status = 'done'
        job.error = None
        job.finished_at = now
    elif job.attempts < MAX_ATTEMPTS:
        job.status = 'queued'
        job.started_at = None
        job.run_after = now + RETRY_DELAY * job.attempts
        job.error = (str(error) or 'خطای نامشخص')[:ERROR_LIMIT]
    else:
        job.status = 'failed'
        job.finished_at = now
        job.error = (str(error) or 'خطای نامشخص')[:ERROR_LIMIT]
    session.flush()
    return job.status


def job_state(session, kind, ref_id):
    """Latest job of one record: status, attempts and its last error."""
    job = session.scalar(select(Job).where(Job.kind == kind, Job.ref_id == ref_id).order_by(Job.id.desc()).limit(1))
    if job is None:
        return None
    return {'id': job.id, 'status': job.status, 'attempts': job.attempts, 'error': job.error, 'run_after': job.run_after, 'finished_at': job.finished_at}


def queue_summary(session):
    from sqlalchemy import func

    counts = dict(session.execute(select(Job.status, func.count(Job.id)).group_by(Job.status)).all())
    return {'queued': counts.get('queued', 0), 'running': counts.get('running', 0), 'done': counts.get('done', 0), 'failed': counts.get('failed', 0)}
