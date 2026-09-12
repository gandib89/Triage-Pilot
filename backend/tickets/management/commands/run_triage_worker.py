import signal
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from tickets.jobs import claim_next_job, default_worker_id, execute_job


class Command(BaseCommand):
    help = 'Consume durable triage jobs with a database lease.'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='Process at most one job and exit.')
        parser.add_argument('--poll-seconds', type=float, default=2.0)

    def handle(self, *args, **options):
        stopping = False

        def stop(*_):
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        worker_id = default_worker_id()
        self.stdout.write(f'Triage worker started: {worker_id}')

        while not stopping:
            close_old_connections()
            job = claim_next_job(worker_id)
            if job:
                execute_job(job.pk)
                if options['once']:
                    break
                continue
            if options['once']:
                break
            time.sleep(max(0.1, options['poll_seconds']))

        close_old_connections()
        self.stdout.write('Triage worker stopped.')
