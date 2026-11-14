from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from app01.models import SubmissionJob
from app01.services.events import add_outbox_event


def submission_job_payload(job):
    return {
        'job_id': str(job.nid),
        'status': job.status,
        'message': job.message,
        'result': job.result,
    }


@shared_task(
    bind=True,
    name='app01.tasks.run_submission_analysis',
    time_limit=120,
    soft_time_limit=110,
    max_retries=2,
)
def run_submission_analysis(self, job_id):
    job = SubmissionJob.objects.select_related('user', 'test').get(nid=job_id)
    if job.status == SubmissionJob.Status.SUCCEEDED:
        return submission_job_payload(job)

    claimed = SubmissionJob.objects.filter(
        nid=job.nid,
        status=SubmissionJob.Status.QUEUED,
    ).update(
        status=SubmissionJob.Status.RUNNING,
        started_at=timezone.now(),
        message='正在生成知识追踪分析',
    )
    if not claimed:
        job.refresh_from_db()
        return submission_job_payload(job)

    job.status = SubmissionJob.Status.RUNNING
    job.message = '正在生成知识追踪分析'
    cache.set(
        f'submission-job:{job.user_id}:{job.nid}',
        submission_job_payload(job),
        timeout=3600,
    )
    try:
        # Import lazily so ordinary web requests do not load PyTorch unless needed.
        from api.views.problem import AceProblemExecuteView

        with transaction.atomic():
            result = AceProblemExecuteView().run_final_analysis(
                user=job.user,
                test_record=job.test,
                submission_time=job.test.test_date,
            )
            job.status = SubmissionJob.Status.SUCCEEDED
            job.message = result.get('message', '智能分析已生成')
            job.result = result
            job.finished_at = timezone.now()
            job.save(update_fields=['status', 'message', 'result', 'finished_at'])
            add_outbox_event(
                topic='learning.analysis.completed',
                event_type='analysis.completed',
                aggregate_type='submission_job',
                aggregate_id=job.nid,
                event_key=job.user_id,
                payload={
                    'job_id': str(job.nid),
                    'user_id': job.user_id,
                    'test_id': job.test_id,
                    'result': result,
                },
            )
    except Exception as exc:
        if self.request.retries < self.max_retries:
            job.status = SubmissionJob.Status.QUEUED
            job.message = '智能分析暂时失败，正在重试'
            job.result = {}
            job.save(update_fields=['status', 'message', 'result'])
            payload = submission_job_payload(job)
            cache.set(f'submission-job:{job.user_id}:{job.nid}', payload, timeout=3600)
            raise self.retry(exc=exc, countdown=2 ** (self.request.retries + 1))

        job.status = SubmissionJob.Status.FAILED
        job.message = '智能分析生成失败'
        job.result = {'error': str(exc)[:1000]}
        job.finished_at = timezone.now()
        job.save(update_fields=['status', 'message', 'result', 'finished_at'])

    payload = submission_job_payload(job)
    cache.set(f'submission-job:{job.user_id}:{job.nid}', payload, timeout=3600)
    return payload


if settings.KAFKA_ENABLED:
    # Retain the optional publisher source without registering it in the
    # current five-service runtime.
    from app01.services.events import publish_pending_events

    @shared_task(name='app01.tasks.publish_outbox_events')
    def publish_outbox_events(limit=100):
        return publish_pending_events(limit=limit)
