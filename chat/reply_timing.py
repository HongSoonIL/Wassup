"""Plan a phone check, a short typing window, and delivery on the character's clock."""

import random
from math import ceil
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from world.clock import KST, REPLY_SCHEDULE_DAYS
from world.models import RoutineTemplate, State


AWAKE_LIMIT = timedelta(hours=3)
CONVERSATION_WINDOW = timedelta(minutes=5)
PHONE_OPEN_WINDOW = timedelta(seconds=30)
# Seconds until the next phone check, before the character's speed multiplier.
CHECK_DELAY = {
    State.FREE: (16, 100),
    State.CLASS: (300, 2400),
    State.MOVING: (60, 600),
    State.LEISURE: (600, 3600),
}


@dataclass(frozen=True)
class ReplyTiming:
    read_at: datetime
    typing_at: datetime
    reply_at: datetime
    tentative_typing_at: datetime | None = None
    tentative_typing_until: datetime | None = None


def followup_timing(delivered_at, text, persona=None, rng=random):
    typing_at = delivered_at + timedelta(seconds=rng.randint(1, 2))
    cps = persona.typing_speed if persona else 6
    duration = timedelta(seconds=max(2, min(8, ceil(len(text) / cps))))
    return typing_at, typing_at + duration


def plan_reply(
    received_at: datetime,
    routines: Iterable[RoutineTemplate],
    *,
    dated_slots=None,
    persona=None,
    continuing=False,
    phone_open=False,
    rng=random,
) -> ReplyTiming:
    now = received_at.astimezone(KST)
    rows = tuple(routines)
    slots_for_day = {} if dated_slots is None else dated_slots

    def slots(day):
        if day in slots_for_day:
            return slots_for_day[day]
        return (row for row in rows if row.weekday == day.weekday())

    current = next(
        (
            r
            for r in sorted(slots(now.date()), key=lambda r: r.start_time, reverse=True)
            if r.start_time <= now.time()
            and (r.end_time == time.min or now.time() < r.end_time)
        ),
        None,
    )
    state = current.state if current else State.FREE
    speed = float(persona.reply_speed) if persona else 1
    cps = persona.typing_speed if persona else 6
    # Estimate a short reply. Model generation is independent from the visible typing signal.
    typing = timedelta(seconds=max(3, min(16, round(rng.randint(26, 55) / cps))))
    pause = timedelta(seconds=rng.randint(1, 3))
    if persona and persona.ignore_percent and rng.randrange(100) < persona.ignore_percent:
        # A glance during an active exchange is shorter than putting the phone away.
        seconds = rng.randint(8, 24) if phone_open else rng.randint(60, 300)
        pause += timedelta(seconds=round(seconds * speed))
    tentative = gap = timedelta(0)
    if persona and persona.hesitation_percent and rng.randrange(100) < persona.hesitation_percent:
        tentative = timedelta(seconds=rng.randint(3, 5))
        gap = timedelta(seconds=rng.randint(3, 6))
    composing = pause + tentative + gap + typing
    delay_range = CHECK_DELAY.get(state, (6, 30))
    if state == State.SLEEP:
        delay_range = (15, 240)
    elif phone_open and state != State.FOCUS:
        delay_range = (1, 3)
    elif continuing and state == State.FREE:
        delay_range = (3, 10)
    elif continuing and state == State.LEISURE:
        delay_range = (10, 60)
    delay = timedelta(seconds=max(2, round(rng.randint(*delay_range) * speed)))

    blocked = []
    for offset in range(REPLY_SCHEDULE_DAYS):
        day = now.date() + timedelta(days=offset)
        for row in slots(day):
            if row.state not in (State.FOCUS, State.SLEEP):
                continue
            end_day = day + timedelta(days=1) if row.end_time == time.min else day
            start = datetime.combine(day, row.start_time, tzinfo=now.tzinfo)
            end = datetime.combine(end_day, row.end_time, tzinfo=now.tzinfo)
            blocked.append((start, end, row.state))

    deadline = now + AWAKE_LIMIT
    available_from = now
    read_at = now + delay
    for start, end, block_state in sorted(blocked):
        if end <= now or (end <= read_at and start > now):
            continue
        if start >= min(read_at + composing, deadline):
            break
        if block_state == State.SLEEP:
            # If a phone check fits before bedtime, finish the turn before sleep.
            if start - available_from > composing + timedelta(seconds=2):
                read_at = min(read_at, start - composing)
                break
            deadline = max(deadline, end + AWAKE_LIMIT)
        available_from = max(available_from, end)
        read_at = max(read_at, end + delay)

    read_at = min(read_at, deadline - composing)
    first_keystroke = read_at + pause
    return ReplyTiming(read_at, first_keystroke + tentative + gap, read_at + composing,
                       first_keystroke if tentative else None, first_keystroke + tentative if tentative else None)
