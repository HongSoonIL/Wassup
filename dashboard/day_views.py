from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from chat.views import form_text
from world.clock import KST, world_now
from world.daylife import ACTIVITY_LIMIT, DIARY_LIMIT, approve_day, ensure_day, save_day
from world.models import Character, CharacterDay, State

from .studio import parse_week_start, publisher_page, render_studio
from .views import operator


DAY_WINDOW = timedelta(days=90)
BLANK_SLOT = {'start': '', 'end': '', 'activity': '', 'state': ''}
WEEKDAYS = ('월', '화', '수', '목', '금', '토', '일')
SLOT_FIELDS = tuple(BLANK_SLOT)


def days_url(character, day, *, week=None):
    query = {'character': character.pk, 'date': day.isoformat()}
    if week is not None:
        query['week_start'] = week.isoformat()
    return reverse('studio-days', query=query)


def display_snapshot(snapshot):
    state_labels = dict(State.choices)
    return {
        'diary': snapshot['diary'],
        'slots': [
            {**slot, 'end': '24:00' if slot['end'] == '00:00' else slot['end'],
             'state_label': state_labels.get(slot['state'], slot['state'])}
            for slot in snapshot['slots']
        ],
    }


def day_selection(request):
    today = timezone.localdate(world_now(), KST)
    first, last = today - DAY_WINDOW, today + DAY_WINDOW
    characters = list(Character.objects.only('id', 'name'))
    selected_week = parse_week_start(request.GET.get('week_start'))
    outside_week = selected_week if selected_week and not first <= selected_week <= last else None
    default_day = selected_week if selected_week and not outside_week else today
    raw_day = request.GET.get('date', default_day.isoformat())
    raw_character = request.GET.get('character')
    try:
        day = date.fromisoformat(raw_day)
        if day.isoformat() != raw_day or not first <= day <= last:
            raise ValueError
    except ValueError:
        day = None
    character = next((item for item in characters if str(item.pk) == raw_character), None)
    if characters and raw_character is None:
        character = characters[0]

    problem = None
    if day is None:
        problem = '오늘을 기준으로 앞뒤 90일 안에서 날짜를 선택해 주세요.'
    elif raw_character is not None and character is None:
        problem = '목록에서 캐릭터를 선택해 주세요.'
    context = {
        'day': day or today, 'character': character, 'characters': characters,
        'first_day': first, 'last_day': last,
        'outside_week': outside_week,
        'studio_week': outside_week or (day - timedelta(days=day.weekday()) if day else None),
    }
    return context, problem


def day_context(context, record, *, draft=None, revision=None):
    character, day = context['character'], context['day']
    context.update({
        'weekday': WEEKDAYS[day.weekday()],
        'previous_url': days_url(character, day - timedelta(days=1)) if day > context['first_day'] else None,
        'next_url': days_url(character, day + timedelta(days=1)) if day < context['last_day'] else None,
        'day_url': days_url(character, day, week=context['outside_week']),
        'record': record,
        'states': State.choices,
        'blank_slot': BLANK_SLOT,
    })
    if record:
        published = record.published
        saved = display_snapshot(record.draft)
        context.update({
            'draft': saved if draft is None else draft,
            'saved_draft': saved,
            'has_unsaved': draft is not None,
            'revision': record.revision if revision is None else revision,
            'published': display_snapshot(published) if published is not None else None,
            'needs_review': record.draft != published,
            'diary_limit': DIARY_LIMIT,
            'activity_limit': ACTIVITY_LIMIT,
        })
    return context


def submitted_draft(post):
    columns = [post.getlist(f'slot_{field}') for field in SLOT_FIELDS]
    if any(len(column) != len(columns[0]) for column in columns):
        raise ValidationError('일과 칸을 모두 확인한 뒤 다시 저장해 주세요.')
    return {
        'diary': form_text(post.get('diary', '')),
        'slots': [dict(zip(SLOT_FIELDS, values)) for values in zip(*columns)],
    }


@require_http_methods(['GET', 'POST'])
@never_cache
@login_required(login_url='/login/')
@publisher_page
@operator
def days_page(request):
    context, problem = day_selection(request)
    character, day = context['character'], context['day']
    if problem or character is None:
        return render_studio(
            request, 'dashboard/days.html', {**context, 'problems': [problem] if problem else []},
            status=400 if problem or request.method == 'POST' else 200,
        )

    record = CharacterDay.objects.filter(character=character, day=day).first()
    if request.method == 'GET':
        return render_studio(request, 'dashboard/days.html', day_context(context, record))

    action = request.POST.get('action')
    removed_slot = request.POST.get('remove_slot')
    revision_text = request.POST.get('revision', '')
    draft = None
    try:
        if action == 'create':
            ensure_day(character, day)
            return redirect(days_url(character, day, week=context['outside_week']))
        if record is None:
            raise ValidationError('먼저 새 초안을 만들어 주세요.')
        if action in ('save', 'add_slot') or removed_slot is not None:
            draft = submitted_draft(request.POST)
        if revision_text != str(record.revision):
            raise ValidationError('다른 변경이 먼저 저장됐어요. 최신 초안을 열어 확인해 주세요.', code='stale')

        if removed_slot is not None:
            slots = draft['slots']
            draft['slots'] = [slot for index, slot in enumerate(slots) if str(index) != removed_slot]
            return render_studio(request, 'dashboard/days.html', day_context(context, record, draft=draft))
        if action == 'add_slot':
            draft['slots'].append(BLANK_SLOT.copy())
            return render_studio(request, 'dashboard/days.html', day_context(context, record, draft=draft))
        if action == 'save':
            slots = [
                {**slot, 'end': '00:00' if slot['end'] == '24:00' else slot['end']}
                for slot in draft['slots'] if any(slot.values())
            ]
            save_day(record.pk, record.revision, diary=draft['diary'], slots=slots, user=request.user)
            messages.success(request, '초안을 저장했어요.')
        elif action == 'restore' and record.published is not None:
            save_day(record.pk, record.revision, **record.published, user=request.user)
            messages.success(request, '승인본을 초안에 복사했어요.')
        elif action == 'approve':
            if record.draft == record.published:
                raise ValidationError('이 초안은 이미 승인됐어요.')
            approve_day(record.pk, record.revision, user=request.user)
            messages.success(request, '일과와 일기를 승인했어요.')
        else:
            raise ValidationError('초안에 적용할 작업을 선택해 주세요.')
    except ValidationError as exc:
        if record:
            current = CharacterDay.objects.filter(pk=record.pk).first()
            conflict = current is None or revision_text != str(current.revision)
        else:
            current, conflict = None, False
        context = day_context(context, current, draft=draft, revision=revision_text if conflict else None)
        return render_studio(request, 'dashboard/days.html', {
            **context, 'problems': exc.messages, 'conflict': conflict,
        }, status=409 if conflict else 422)
    return redirect(days_url(character, day, week=context['outside_week']))
