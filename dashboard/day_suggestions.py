from datetime import datetime, time, timedelta
import logging
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from llm.day_draft import propose_day
from world.clock import world_now
from world.models import CharacterDay, FeedPost, SchoolEvent


KST = ZoneInfo('Asia/Seoul')
CLAIM_LIFETIME = timedelta(minutes=2)
logger = logging.getLogger(__name__)


def editorial_context(record):
    start = datetime.combine(record.day, time.min, KST)
    end = start + timedelta(days=1)
    character = record.character
    previous = CharacterDay.objects.filter(
        character=character, day__lt=record.day, published__isnull=False,
    ).order_by('-day')[:3]
    posts = FeedPost.objects.filter(
        Q(event_at__gte=start, event_at__lt=end) | Q(publish_at__gte=start, publish_at__lt=end),
        character=character, state__in=[FeedPost.State.SCHEDULED, FeedPost.State.PUBLISHED],
    ).order_by('publish_at', 'pk')
    anchors, fixed_times = [], []
    for post in posts:
        times = [value.astimezone(KST) for value in (post.event_at, post.publish_at) if value]
        fixed_times.extend(value.strftime('%H:%M') for value in times if start <= value < end)
        anchors.append({'facts': post.public_facts, 'times': [value.isoformat() for value in times]})
    slots = record.draft['slots']
    flexible = []
    for index, slot in enumerate(slots):
        until = '24:00' if slot['end'] == '00:00' else slot['end']
        if slot['state'] in ('free', 'leisure') and not any(slot['start'] <= t < until for t in fixed_times):
            flexible.append(index)
    return {
        'day': record.day.isoformat(), 'name': character.name, 'major': character.major,
        'personality': character.persona.personality if hasattr(character, 'persona') else '',
        'slots': slots, 'eligible_indexes': flexible, 'draft_diary': record.draft['diary'],
        'previous_days': [{'date': day.day.isoformat(), 'diary': day.published['diary']} for day in previous],
        'approved_posts': anchors,
        'calendar': list(SchoolEvent.objects.filter(start_date__lte=record.day, end_date_exclusive__gt=record.day)
                         .order_by('start_date', 'pk').values_list('label', flat=True)),
    }


def suggest(record, revision, *, user, now):
    from world.daylife import save_day

    token = uuid4()
    claim = CharacterDay.objects.filter(pk=record.pk, revision=revision)
    if user is None:
        claim = claim.filter(revision=1, edited_by__isnull=True, published__isnull=True,
                             suggestion_claimed_at__isnull=True)
    available = Q(suggestion_token__isnull=True) | Q(suggestion_claimed_at__lt=now - CLAIM_LIFETIME)
    if not claim.filter(available).update(suggestion_token=token, suggestion_claimed_at=now):
        raise ValidationError('다른 편집이나 제안이 먼저 시작됐어요. 최신 초안을 확인해 주세요.')
    try:
        proposal = propose_day(editorial_context(record))
        with transaction.atomic():
            current = CharacterDay.objects.select_for_update().get(pk=record.pk)
            if current.suggestion_token != token or current.revision != revision:
                raise ValidationError('제안을 받는 동안 초안이 바뀌었어요. 최신 초안을 확인해 주세요.')
            return save_day(record.pk, revision, **proposal, user=user)
    finally:
        CharacterDay.objects.filter(pk=record.pk, suggestion_token=token).update(suggestion_token=None)


def suggest_next_day(now):
    local = now.astimezone(KST)
    if settings.LLM_BACKEND != 'openai' or local.hour < 3:
        return
    # Each untouched date gets a single automatic attempt. Operators can retry from the editor.
    record = CharacterDay.objects.filter(
        day__range=(local.date(), local.date() + timedelta(days=1)),
        revision=1, published__isnull=True, edited_by__isnull=True, suggestion_claimed_at__isnull=True,
    ).select_related('character__persona').order_by('day', 'character_id').first()
    if record:
        try:
            suggest(record, record.revision, user=None, now=now)
        except ValidationError:
            logger.info('Kept local day draft %s available for review.', record.pk)


@require_POST
@never_cache
@login_required
def suggest_page(request, pk):
    if not request.user.has_perm('world.publish_week'):
        raise PermissionDenied
    record = get_object_or_404(CharacterDay.objects.select_related('character__persona'), pk=pk)
    if request.POST.get('revision') != str(record.revision):
        messages.error(request, '초안이 바뀌었어요. 최신 버전을 확인해 주세요.')
    else:
        try:
            suggest(record, record.revision, user=request.user, now=world_now())
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
        else:
            messages.success(request, 'AI 제안을 초안에 저장했어요. 일기와 일과를 확인한 뒤 승인해 주세요.')
    return redirect(reverse('studio-days', query={'character': record.character_id, 'date': record.day.isoformat()}))
