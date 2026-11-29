import time
from concurrent.futures import ThreadPoolExecutor, wait

from django.core.management.base import BaseCommand, CommandError
from django.db import OperationalError, close_old_connections, connections

from world.clock import world_now
from world.daylife import ensure_due_days
from world.publication import available_weeks, dispatch_publications, ensure_due_week, generate_week


def generate_batch():
    # Each worker has its own connection and runs at most one paid request at a time.
    close_old_connections()
    try:
        ensure_due_week()
        for week_id in list(available_weeks().values_list('pk', flat=True)[:10]):
            generate_week(week_id)
    finally:
        connections.close_all()


def generate_days():
    from dashboard.day_suggestions import suggest_next_day

    close_old_connections()
    try:
        now = world_now()
        ensure_due_days(now)
        suggest_next_day(now)
    finally:
        connections.close_all()


class Command(BaseCommand):
    help = '한국 시각 기준 일상 초안, 다음 주 계획과 예약 게시물을 처리한다.'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true')
        parser.add_argument('--interval', type=float, default=1)

    def handle(self, *args, **options):
        interval = options['interval']
        if not 0 < interval <= 60:
            raise CommandError('interval must be between 0 and 60 seconds.')
        with ThreadPoolExecutor(max_workers=2) as generator:
            batch = daily = None
            weekly_done = daily_done = False
            next_daily = 0
            while True:
                close_old_connections()
                try:
                    dispatch_publications()
                    if batch is None and not weekly_done:
                        batch = generator.submit(generate_batch)
                    if daily is None and not daily_done and time.monotonic() >= next_daily:
                        daily = generator.submit(generate_days)
                        next_daily = time.monotonic() + 60
                    if batch is not None and batch.done():
                        completed, batch = batch, None
                        completed.result()
                        weekly_done = options['once']
                    if daily is not None and daily.done():
                        completed, daily = daily, None
                        completed.result()
                        daily_done = options['once']
                    if weekly_done and daily_done:
                        return
                except OperationalError as exc:
                    if options['once']:
                        raise
                    self.stderr.write(str(exc))
                pending = [job for job in (batch, daily) if job is not None]
                if options['once'] and pending:
                    # Keep checking due posts while inference is in flight, even for --once.
                    wait(pending, timeout=interval)
                else:
                    time.sleep(interval)
