"""세계 시계.

캐릭터의 일과와 메시지 시각은 timezone.now() 대신 world_now()로 읽는다.
발표 때 "목요일 21:58"처럼 시각을 옮기거나 배속(WORLD_CLOCK_SPEED)을 걸려면
이 함수 하나만 고치면 되게 하려는 것이다. 지금은 실제 시각을 그대로 돌려준다.
"""
from dataclasses import dataclass
from datetime import time, timedelta
from zoneinfo import ZoneInfo

from django.db.models import BigIntegerField, Case, Exists, Q, Subquery, When
from django.utils import timezone


KST = ZoneInfo('Asia/Seoul')
REPLY_SCHEDULE_DAYS = 8


@dataclass(frozen=True)
class DatedRoutine:
    start_time: time
    end_time: time
    activity: str
    state: str


def world_now():
    return timezone.now()


def active_routines(at):
    from .models import RoutineTemplate

    local = timezone.localtime(at, KST)
    return (
        RoutineTemplate.objects.filter(weekday=local.weekday(), start_time__lte=local.time())
        .filter(Q(end_time__gt=local.time()) | Q(end_time='00:00'))
        .order_by('-start_time', 'pk')
    )


def approved_on(character_id, day, known_at):
    from .models import CharacterDay

    return CharacterDay.objects.filter(character_id=character_id, day=day, published_at__lte=known_at)


def active_slot_value(at, field, character_id):
    """Select a dated or weekly value in the same query as a room list."""
    from .models import DaySlot

    local = at.astimezone(KST)
    approved = approved_on(character_id, local.date(), at)
    dated = DaySlot.objects.filter(
        character_day__character_id=character_id, character_day__day=local.date(),
        character_day__published_at__lte=at, start_time__lte=local.time(),
    ).filter(
        Q(end_time__gt=local.time()) | Q(end_time=time.min)
    )
    weekly = active_routines(at).filter(character_id=character_id)
    if field == 'pk':
        # A new approval replaces projected slots. Negative ids distinguish them from weekly rows.
        return Case(When(Exists(approved), then=-Subquery(dated.order_by().values('pk')[:1])),
                    default=Subquery(weekly.values('pk')[:1]), output_field=BigIntegerField())
    return Case(When(Exists(approved), then=Subquery(dated.order_by().values(field)[:1])),
                default=Subquery(weekly.values(field)[:1]))


def dated_slots(payload):
    return tuple(
        DatedRoutine(time.fromisoformat(slot['start']), time.fromisoformat(slot['end']), slot['activity'], slot['state'])
        for slot in payload['slots']
    )


def slot_in_day(payload, local_time):
    return next((slot for slot in dated_slots(payload) if slot.start_time <= local_time
                 and (slot.end_time == time.min or slot.end_time > local_time)), None)


def schedule_at(character, at, *, known_at=None):
    """Return the live slot and its dated approval, including an approved gap."""
    local = at.astimezone(KST)
    record = approved_on(character.pk, local.date(), known_at or at).only(
        'day', 'published', 'published_revision',
    ).first()
    if record:
        return slot_in_day(record.published, local.time()), record
    return active_routines(at).filter(character=character).first(), None


def routine_at(character, at):
    return schedule_at(character, at)[0]


def reply_schedule(character, at):
    from .models import CharacterDay

    start = at.astimezone(KST).date()
    days = CharacterDay.objects.filter(
        character=character, day__gte=start, day__lt=start + timedelta(days=REPLY_SCHEDULE_DAYS),
        published_at__lte=at,
    ).values_list('day', 'published')
    return {day: dated_slots(payload) for day, payload in days}
