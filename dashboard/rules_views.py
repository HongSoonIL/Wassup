from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from chat.views import error, form_text, json_response, login_required_json
from llm.dialogue import (
    INSTRUCTIONS, OPERATOR_TONE_INSTRUCTIONS, PHOTO_INSTRUCTIONS, POST_CONTINUITY_INSTRUCTIONS,
    PREFERENCE_INSTRUCTIONS, USER_PHOTO_INSTRUCTIONS,
)
from world.publication import ReviewError
from world.weekly import bounded_text

from .rules_models import DialogueRules, TONE_GUIDANCE_LIMIT
from .studio import parse_week_start, render_studio
from .views import body


CHANGE_PERMISSION = 'dashboard.change_dialoguerules'
APPLICATION_SCOPE = (
    '저장 후 시작하는 새 채팅 답장 생성부터 적용돼요. 이미 생성된 답장, 진행 중인 생성, '
    '위기 안내와 코드에서 정한 대체 답장은 그대로예요.'
)
FIXED_RULES = (
    {
        'title': '기본 대화 규칙',
        'text': INSTRUCTIONS,
    },
    {
        'title': '사용자가 보낸 사진',
        'text': USER_PHOTO_INSTRUCTIONS,
    },
    {
        'title': '공유한 프로필 취향',
        'text': PREFERENCE_INSTRUCTIONS,
    },
    {
        'title': '친구 사진과 피드 이력',
        'text': PHOTO_INSTRUCTIONS + '\n\n' + POST_CONTINUITY_INSTRUCTIONS,
    },
    {
        'title': '말투 지침의 우선순위',
        'text': OPERATOR_TONE_INSTRUCTIONS,
    },
)


def can_review_rules(user):
    return user.has_perm('world.publish_week') or user.has_perm(CHANGE_PERMISSION)


def rules_state(rules):
    return {'revision': rules.revision, 'tone_guidance': rules.tone_guidance}


def rules_document(rules, can_edit):
    return {
        **rules_state(rules),
        'can_edit': can_edit,
        'tone_guidance_limit': TONE_GUIDANCE_LIMIT,
        'application_scope': APPLICATION_SCOPE,
        'fixed_rules': FIXED_RULES,
    }


@transaction.atomic
def save_rules(revision, guidance):
    if type(revision) is not int or revision < 0:
        raise ReviewError(400, 'invalid_revision', '규칙의 버전을 확인해 주세요.')
    if not bounded_text(guidance, TONE_GUIDANCE_LIMIT, allow_empty=True):
        raise ReviewError(400, 'invalid_guidance', f'말투 지침을 {TONE_GUIDANCE_LIMIT}자 이내로 입력해 주세요.')
    try:
        guidance.encode('utf-8')
    except UnicodeEncodeError:
        raise ReviewError(400, 'invalid_guidance', '말투 지침에 저장할 수 없는 문자가 있어요.') from None

    rules, _ = DialogueRules.objects.select_for_update().get_or_create(pk=DialogueRules.SINGLETON_PK)
    if revision != rules.revision:
        raise ReviewError(
            409, 'rules_changed', '다른 변경이 먼저 저장됐어요. 현재 적용 중인 지침을 확인해 주세요.',
            current=rules_state(rules),
        )
    rules.revision += 1
    rules.tone_guidance = guidance.strip()
    rules.save(update_fields=['revision', 'tone_guidance'])
    return rules


@require_http_methods(['GET', 'PUT'])
@never_cache
@login_required_json
@ensure_csrf_cookie
def rules_api(request):
    can_edit = request.user.has_perm(CHANGE_PERMISSION)
    if not can_review_rules(request.user):
        return error(403, '대화 규칙을 볼 권한이 필요해요.')
    if request.method == 'GET':
        return json_response(rules_document(DialogueRules.current(), can_edit))
    if not can_edit:
        return error(403, '대화 규칙 변경 권한이 필요해요.')
    try:
        data = body(request)
        if data.keys() != {'revision', 'tone_guidance'}:
            raise ReviewError(400, 'invalid_fields', '버전과 말투 지침을 보내 주세요.')
        rules = save_rules(data['revision'], data['tone_guidance'])
    except ReviewError as exc:
        return json_response(exc.body, exc.status)
    return json_response(rules_document(rules, can_edit))


@require_http_methods(['GET', 'POST'])
@never_cache
@login_required(login_url='/login/')
def rules_page(request):
    can_edit = request.user.has_perm(CHANGE_PERMISSION)
    if not can_review_rules(request.user):
        raise PermissionDenied

    if request.method == 'GET':
        rules = DialogueRules.current()
        return render_studio(request, 'dashboard/rules.html', {
            **rules_document(rules, can_edit),
            'draft': rules.tone_guidance,
            'notice': {
                'saved': '말투 지침을 저장했어요.',
                'reset': '기본 대화 규칙으로 되돌렸어요.',
            }.get(request.GET.get('result')),
        })

    if not can_edit:
        raise PermissionDenied('대화 규칙은 볼 수만 있는 계정이에요. 바꾸려면 변경 권한이 필요해요.')
    revision_text = request.POST.get('revision', '')
    revision = None
    if len(revision_text) <= 19 and revision_text.isascii() and revision_text.isdigit():
        revision = int(revision_text)
    draft = form_text(request.POST.get('tone_guidance', ''))
    action = request.POST.get('action')
    try:
        if action not in ('save', 'reset'):
            raise ReviewError(400, 'invalid_action', '저장하거나 기본값으로 되돌려 주세요.')
        rules = save_rules(revision, '' if action == 'reset' else draft)
    except ReviewError as exc:
        rules = DialogueRules.current()
        return render_studio(request, 'dashboard/rules.html', {
            **rules_document(rules, can_edit),
            'draft': draft,
            'problem': exc.body['detail'],
            'conflict': exc.status == 409 or revision != rules.revision,
        }, status=exc.status)
    result = 'saved' if rules.tone_guidance else 'reset'
    query = {'result': result}
    week = parse_week_start(request.GET.get('week_start'))
    if week and request.user.has_perm('world.publish_week'):
        query['week_start'] = week.isoformat()
    return redirect(reverse('studio-rules', query=query))
