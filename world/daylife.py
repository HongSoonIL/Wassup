"""Prepare and approve the shared life of a character on a Korean calendar day."""

import re
from datetime import date, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction

from .clock import KST, world_now
from .models import Character, CharacterDay, DaySlot, FeedPost, State


DIARY_LIMIT = 4_000
ACTIVITY_LIMIT = 100
DAILY_CUTOFF = time(3)
CLOCK_PATTERN = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')
NOT_DATABASE_TEXT = re.compile(r'[\x00\ud800-\udfff]')

# Each event expands an activity the character actually has on this day's template.
ROUTINE_DETAILS = {
    '도현': (
        (('카페 알바',), (
            '마감하면서 물때 낀 우유 피처 두 개를 따로 닦았어.',
            '알바 끝나기 전에 카운터 아래 떨어진 원두를 쓸었어.',
            '마감할 때 테이크아웃 뚜껑 한 줄을 새로 채웠어.',
        )),
        (('점심', '학식'), (
            '학식에서 국이 생각보다 뜨거워서 밥부터 먹었어.',
            '점심 먹을 때 반찬 중에 감자조림이 제일 괜찮았어.',
            '배고파서 학식에 나온 밥부터 다 먹었어.',
            '점심시간에 숟가락 찾느라 식판 내려놓고 한 번 다시 갔어.',
        )),
    ),
    '서윤': (
        (('시안', '작업실'), (
            '작업실에서 제목을 두 가지 크기로 뽑아서 벽에 나란히 붙였어.',
            '시안을 종이에 뽑아 보니까 맨 아래 글줄이 답답해 보여서 여백을 조금 넓혔어.',
            '작업실에서 앞면에 연필 자국이 남은 종이 뒷면에 새 구도를 그려 봤어.',
            '화면을 잠깐 꺼 두고 인쇄한 시안끼리만 놓고 봤어. 종이에서 색이 다르게 보이더라.',
        )),
        (('두부',), (
            '두부가 담요 접힌 틈에 코를 넣고 자길래 그대로 뒀어.',
            '두부가 빈 종이 상자에 들어가서 꼬리만 밖에 나와 있었어.',
            '두부가 깃털 장난감을 밀어 넣어서 소파 밑에서 꺼냈어.',
        )),
    ),
}

FREE_TIME_DETAILS = {
    '도현': (
        ('커피 내리는 중', '커피를 내리고 남은 원두 봉투를 집게로 닫아 뒀어.'),
        ('운동화 끈 바꾸는 중', '운동화 끈 한쪽 끝이 풀려서 남는 끈으로 바꿨어.'),
        ('장 본 거 정리하는 중', '장을 보고 와서 얼음부터 냉동실에 넣었어.'),
    ),
    '서윤': (
        ('두부랑 쉬는 중', '두부가 담요 한가운데에 앉아 버려서 옆에 남은 자리에서 쉬었어.'),
        ('스케치북 정리하는 중', '스케치북에서 떨어진 낱장을 주워서 작은 집게로 묶어 뒀어.'),
        ('두부 장난감 찾는 중', '두부 장난감이 책장 밑에 들어가 있어서 자를 밀어 넣어 꺼냈어.'),
    ),
}
DEFAULT_FREE_TIME_DETAILS = (
    ('책상 정리하는 중', '책상 위에 쌓여 있던 영수증을 모아서 버렸어.'),
    ('산책 중', '잠깐 걸으러 나갔다가 신호를 기다리면서 신발 끈을 다시 묶었어.'),
    ('빨래 개는 중', '마른 수건을 개서 선반 위에 올려 뒀어.'),
)


def _text(value, limit, subject):
    if not isinstance(value, str) or len(value) > limit or NOT_DATABASE_TEXT.search(value):
        raise ValidationError(f'{subject} {limit:,}자 이하의 올바른 글이어야 해요.')
    return value.strip()


def _clock(value, *, end=False):
    if end and value == '24:00':
        value = '00:00'
    if not isinstance(value, str) or not CLOCK_PATTERN.fullmatch(value):
        raise ValidationError('일과 시각을 HH:MM 형식으로 입력해 주세요.')
    hour, minute = map(int, value.split(':'))
    return (1440 if end and not hour and not minute else hour * 60 + minute), value


def _payload(diary, slots):
    diary = _text(diary, DIARY_LIMIT, '일기는')
    if not isinstance(slots, list) or len(slots) > 1440:
        raise ValidationError('일과를 시간 칸 목록으로 입력해 주세요.')
    normalized = []
    for slot in slots:
        if not isinstance(slot, dict) or set(slot) != {'start', 'end', 'activity', 'state'}:
            raise ValidationError('각 일과에는 시작, 끝, 활동, 상태가 필요해요.')
        start_minute, start = _clock(slot['start'])
        end_minute, end = _clock(slot['end'], end=True)
        activity = _text(slot['activity'], ACTIVITY_LIMIT, '활동은')
        state = slot['state']
        if not activity or state not in State.values:
            raise ValidationError('활동을 입력하고 올바른 상태를 골라 주세요.')
        if start_minute >= end_minute:
            raise ValidationError('끝 시각이 시작 시각보다 늦어야 해요. 자정을 넘는 일과는 날짜별로 나눠 주세요.')
        normalized.append((start_minute, end_minute, {'start': start, 'end': end, 'activity': activity, 'state': state}))
    normalized.sort(key=lambda item: item[0])
    previous_end = 0
    for start, end, _ in normalized:
        if start < previous_end:
            raise ValidationError('겹치는 일과 시간을 바꿔 주세요.')
        previous_end = end
    return {'diary': diary, 'slots': [slot for _, _, slot in normalized]}


def _label(minute):
    hour, minute = divmod(minute % 1440, 60)
    return f'{hour:02}:{minute:02}'


def _routine_blocks(character, day):
    rows = []
    for routine in character.routines.filter(weekday=day.weekday()).order_by('start_time', '-pk'):
        start = routine.start_time.hour * 60 + routine.start_time.minute
        end = routine.end_time.hour * 60 + routine.end_time.minute or 1440
        if start < end and routine.activity.strip() and routine.state in State.values:
            rows.append((start, end, routine.activity, routine.state))
    # Older templates can overlap. At each boundary the latest starting slot wins.
    boundaries = sorted({minute for start, end, _, _ in rows for minute in (start, end)})
    blocks = []
    for start, end in zip(boundaries, boundaries[1:]):
        activity = next((row[2:] for row in reversed(rows) if row[0] <= start < row[1]), None)
        if activity is None:
            continue
        if blocks and blocks[-1][1] == start and blocks[-1][2:] == activity:
            blocks[-1] = (blocks[-1][0], end, *activity)
        else:
            blocks.append((start, end, *activity))
    return blocks


def _draft_detail(character, day, blocks):
    variation = day.toordinal() + character.pk
    for keywords, phrases in ROUTINE_DETAILS.get(character.name, ()):
        if any(word in label for _, _, label, _ in blocks for word in keywords):
            return phrases[variation % len(phrases)]

    variants = FREE_TIME_DETAILS.get(character.name, DEFAULT_FREE_TIME_DETAILS)
    end = 10 * 60
    for next_start, next_end, _, _ in [*blocks, (21 * 60, 21 * 60, '', '')]:
        if end + 30 <= min(next_start, 21 * 60):
            activity, detail = variants[variation % len(variants)]
            blocks.append((end, end + 30, activity, State.FREE))
            return detail
        end = max(end, next_end)
    return ''


def _continuity(character, day, now):
    # In a draft for tomorrow, today's approved diary still describes a day in progress.
    before = min(day, now.astimezone(KST).date())
    boundary = min(datetime.combine(day, time.min, KST), now)
    if before > date.min:
        previous = CharacterDay.objects.filter(
            character=character, day=before - timedelta(days=1), published_at__lte=now,
        ).first()
        if previous and previous.published:
            detail = previous.published['diary'].split('\n\n', 1)[0][:280]
            if detail:
                yield f'{previous.day:%m월 %d일} 일기에서 이어지는 기록: {detail}'
    for event_at, facts in (
        FeedPost.objects.filter(character=character, state=FeedPost.State.PUBLISHED,
                                published_at__lte=now, event_at__lt=boundary)
        .exclude(public_facts=[]).order_by('-event_at', '-pk')
        .values_list('event_at', 'public_facts')[:3]
    ):
        facts = [fact for fact in facts if isinstance(fact, str) and fact.strip()]
        if facts:
            yield f'{event_at.astimezone(KST):%m월 %d일} 공개 기록: {facts[0][:280]}'
            break


def _generate_draft(character, day, now):
    blocks = _routine_blocks(character, day)
    diary = _draft_detail(character, day, blocks)
    if not diary:
        planned = [activity for _, _, activity, state in blocks if state != State.SLEEP]
        diary = ('하루 일과: ' + ', '.join(dict.fromkeys(planned))[:500]) if planned else ''
    if diary:
        diary = '\n\n'.join([diary, *_continuity(character, day, now)])
    return _payload(diary, [
        {'start': _label(start), 'end': _label(end), 'activity': activity, 'state': state}
        for start, end, activity, state in blocks
    ])


def ensure_day(character, day):
    """Return the persisted draft, creating it at most once per character and date."""
    return _ensure_day(character, day, world_now())


def _ensure_day(character, day, now):
    if type(day) is not date:
        raise ValidationError('올바른 날짜를 선택해 주세요.')
    record, _ = CharacterDay.objects.get_or_create(
        character=character, day=day, defaults={'draft': lambda: _generate_draft(character, day, now)},
    )
    return record


def ensure_due_days(now=None):
    """Catch up today, and prepare tomorrow from the 03:00 KST cutoff."""
    now = now or world_now()
    local = now.astimezone(KST)
    due = [local.date()]
    if local.time() >= DAILY_CUTOFF:
        due.append(local.date() + timedelta(days=1))
    for day in due:
        for character in Character.objects.exclude(days__day=day):
            _ensure_day(character, day, now)


def _locked_day(record_id, revision):
    if type(record_id) is not int or record_id <= 0:
        raise ValidationError('편집할 일상을 선택해 주세요.')
    record = CharacterDay.objects.select_for_update().filter(pk=record_id).first()
    if record is None or type(revision) is not int or record.revision != revision:
        raise ValidationError('일상이 변경됐어요. 새로고침한 뒤 다시 시도해 주세요.', code='stale')
    return record


@transaction.atomic
def save_day(record_id, revision, *, diary, slots, user):
    record = _locked_day(record_id, revision)
    record.draft = _payload(diary, slots)
    record.revision += 1
    record.edited_by = user
    record.save(update_fields=['draft', 'revision', 'edited_by'])
    return record


@transaction.atomic
def approve_day(record_id, revision, *, user):
    record = _locked_day(record_id, revision)
    payload = _payload(record.draft.get('diary'), record.draft.get('slots'))
    if not payload['diary']:
        raise ValidationError('일기를 작성한 뒤 공개해 주세요.')
    record.revision += 1
    record.published_revision = record.revision
    record.published = payload
    record.published_at = world_now()
    record.approved_by = user
    record.save(update_fields=['revision', 'published_revision', 'published', 'published_at', 'approved_by'])
    record.published_slots.all().delete()
    DaySlot.objects.bulk_create([
        DaySlot(character_day=record, start_time=time.fromisoformat(slot['start']),
                end_time=time.fromisoformat(slot['end']), activity=slot['activity'], state=slot['state'])
        for slot in payload['slots']
    ])
    return record


def approved_days(character, now):
    return CharacterDay.objects.filter(character=character, published_at__lte=now).only(
        'day', 'published', 'published_revision',
    )
