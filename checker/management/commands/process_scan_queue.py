"""
Processes queued scans without Celery/Redis. Intended to be scheduled as a cron job
on hosts (like shared cPanel hosting) where a persistent background worker isn't available.

Example crontab / cPanel "Cron Jobs" entry, running every minute:
    * * * * * /home/youruser/plagcheck_pro_free/venv/bin/python \
              /home/youruser/plagcheck_pro_free/manage.py process_scan_queue >> /home/youruser/scan_queue.log 2>&1

Only does anything when SCAN_BACKEND=cron in .env. If SCAN_BACKEND=celery (the default,
for a VPS/Docker deployment with Redis), this command exits immediately without touching
the queue, since the Celery worker is already handling it.
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from checker.models import Submission, SystemSettings
from checker.services.scan import run_scan


class Command(BaseCommand):
    help = "Process queued submissions one at a time (cron-based alternative to a Celery worker)."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=3,
                            help="Max number of queued submissions to process in this run (default 3).")

    def handle(self, *args, **options):
        if settings.SCAN_BACKEND != "cron":
            self.stdout.write("SCAN_BACKEND is not 'cron' - nothing to do here (Celery handles the queue).")
            return

        if not SystemSettings.load().serper_api_key:
            self.stdout.write("No API key set yet - documents stay queued and start once an admin adds the key.")
            return

        limit = options["limit"]
        queued = list(Submission.objects.filter(status=Submission.Status.QUEUED, scan_unlocked=True)
                      .order_by("created_at")[:limit])
        if not queued:
            self.stdout.write("No queued submissions.")
            return

        for sub in queued:
            self.stdout.write(f"Scanning submission #{sub.pk} ({sub.title!r})...")
            try:
                run_scan(sub.pk)
            except Exception as exc:  # noqa - one bad submission must not stop the cron run
                self.stderr.write(f"  Submission #{sub.pk} failed: {exc}")
            else:
                sub.refresh_from_db()
                self.stdout.write(f"  -> {sub.status} (similarity: {sub.similarity_percent})")

        self.stdout.write(self.style.SUCCESS(f"Processed {len(queued)} submission(s)."))
