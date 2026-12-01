from celery import shared_task


@shared_task
def scan_submission(submission_id, full=False):
    from .services.scan import run_scan
    run_scan(submission_id, full=full)
