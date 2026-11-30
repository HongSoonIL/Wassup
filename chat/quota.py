from datetime import datetime, time, timedelta
from math import ceil
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model

from .models import DailyChatUsage, Message

SEOUL = ZoneInfo('Asia/Seoul')


class DailyLimitReached(Exception):
    def __init__(self, retry_after):
        self.retry_after = retry_after


def current_usage(user_id, now):
    """Lock the account and initialize its counter while today's messages still exist."""
    today = now.astimezone(SEOUL).date()
    get_user_model().objects.select_for_update(no_key=True).only('pk').get(pk=user_id)
    usage = DailyChatUsage.objects.filter(pk=user_id).first()
    if not usage:
        # Include messages accepted earlier on the day this counter was rolled out.
        start = datetime.combine(today, time.min, tzinfo=SEOUL)
        prior = Message.objects.for_dialogue().filter(
            room__user_id=user_id, sender=Message.Sender.USER, created_at__gte=start, created_at__lte=now,
        ).count()
        usage = DailyChatUsage(user_id=user_id, day=today, sent=prior)
    if usage.day != today:
        usage.day, usage.sent = today, 0
    return usage


def count_send(user_id, now):
    """Called inside message acceptance. Serialize sends from different rooms too."""
    usage = current_usage(user_id, now)
    if usage.sent >= settings.CHAT_DAILY_MESSAGE_LIMIT:
        reset = datetime.combine(usage.day + timedelta(days=1), time.min, tzinfo=SEOUL)
        raise DailyLimitReached(max(1, ceil((reset - now).total_seconds())))
    usage.sent += 1
    usage.save()
