import logging
import socket
import uuid
from datetime import timedelta

from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone

from .agent import apply_triage
from .models import DecisionLog, TriageJob


logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
# Detailed external/model errors stay in protected logs. The database and
# staff-facing API receive a stable, non-sensitive message.
TRIAGE_FAILED = (
    'Triage failed after the last automatic attempt. '
    'A person must handle this ticket or rerun triage.')


def default_worker_id() -> str:
    return f'{socket.gethostname()}:{uuid.uuid4().hex[:12]}'


def enqueue_triage(decision_id: int, *, reset_attempts: bool = False) -> TriageJob:
    """Create/requeue one idempotent work item for a decision."""
    with transaction.atomic():
        decision = DecisionLog.objects.select_for_update().get(pk=decision_id)
        if decision.human_decision:
            raise ValueError('This ticket has already been decided by a human.')
        job, _ = TriageJob.objects.select_for_update().get_or_create(decision=decision)
        if job.state == 'running' and job.locked_at and job.locked_at >= timezone.now() - LEASE:
            return job
        job.state = 'queued'
        job.available_at = timezone.now()
        job.locked_at = None
        job.worker_id = ''
        job.last_error_code = ''
        if reset_attempts:
            job.attempts = 0
        job.save(update_fields=[
            'state', 'available_at', 'locked_at', 'worker_id',
            'last_error_code', 'attempts', 'updated_at'])
        decision.triage_error = ''
        decision.save(update_fields=['triage_error'])
        return job


def claim_next_job(worker_id: str) -> TriageJob | None:
    """Lease one ready job. PostgreSQL workers skip rows claimed by peers."""
    now = timezone.now()
    with transaction.atomic():
        stale = TriageJob.objects.select_for_update().filter(
            state='running', locked_at__lt=now - LEASE)
        for dead in stale.filter(attempts__gte=F('max_attempts')):
            _record_failure(dead, 'worker_lease_expired')
        stale.filter(attempts__lt=F('max_attempts')).update(
            state='queued', available_at=now, locked_at=None, worker_id='',
            last_error_code='worker_lease_expired')

        queryset = TriageJob.objects.filter(
            state='queued', available_at__lte=now,
            attempts__lt=F('max_attempts')).order_by('available_at', 'id')
        if connection.features.has_select_for_update_skip_locked:
            queryset = queryset.select_for_update(skip_locked=True)
        else:
            queryset = queryset.select_for_update()
        job = queryset.first()
        if not job:
            return None
        job.state = 'running'
        job.attempts += 1
        job.locked_at = now
        job.worker_id = worker_id
        job.save(update_fields=[
            'state', 'attempts', 'locked_at', 'worker_id', 'updated_at'])
        return job


def execute_job(job_id: int) -> bool:
    job = TriageJob.objects.select_related('decision__ticket').get(pk=job_id)
    if (job.decision.human_decision or job.decision.ticket.deleted_at
            or job.decision.ticket.status == 'closed'):
        _finish_cancelled(job_id)
        return True
    try:
        result = apply_triage(job.decision.ticket, job.decision)
    except Exception:
        logger.exception(
            'Triage job failed job_id=%s decision_id=%s attempt=%s',
            job.pk, job.decision_id, job.attempts)
        with transaction.atomic():
            locked = TriageJob.objects.select_for_update().get(pk=job_id)
            _record_failure(locked, 'triage_execution_failed')
        return False

    if result.get('cancelled'):
        _finish_cancelled(job_id)
        return True

    with transaction.atomic():
        locked = TriageJob.objects.select_for_update().get(pk=job_id)
        locked.state = 'succeeded'
        locked.locked_at = None
        locked.worker_id = ''
        locked.last_error_code = ''
        locked.save(update_fields=[
            'state', 'locked_at', 'worker_id', 'last_error_code', 'updated_at'])
    return True


def _record_failure(job: TriageJob, error_code: str) -> None:
    """Requeue a failed attempt, or fail the job once none are left.

    The caller holds the row lock on `job`.
    """
    if job.attempts < job.max_attempts:
        job.state = 'queued'
        job.available_at = timezone.now() + timedelta(seconds=2 ** job.attempts * 5)
        message = ''
    else:
        job.state = 'failed'
        message = TRIAGE_FAILED
    DecisionLog.objects.filter(
        pk=job.decision_id, human_decision__isnull=True,
    ).update(triage_error=message)
    job.locked_at = None
    job.worker_id = ''
    job.last_error_code = error_code
    job.save(update_fields=[
        'state', 'available_at', 'locked_at', 'worker_id',
        'last_error_code', 'updated_at'])


def _finish_cancelled(job_id: int) -> None:
    with transaction.atomic():
        locked = TriageJob.objects.select_for_update().get(pk=job_id)
        locked.state = 'cancelled'
        locked.locked_at = None
        locked.worker_id = ''
        locked.last_error_code = ''
        locked.save(update_fields=[
            'state', 'locked_at', 'worker_id', 'last_error_code', 'updated_at'])
