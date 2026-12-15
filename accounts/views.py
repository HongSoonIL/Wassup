import json
from hashlib import sha256
from urllib.parse import urlsplit

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods

from chat.views import chat_runtime_context, error, json_response, login_required_json

from .forms import ProfileForm, SignupForm
from .login_form import MemberLoginForm
from .models import SignupInvite, User, validate_shared_preferences
from .settings_views import settings_page


def safe_next(request):
    target = request.POST.get('next', request.GET.get('next', '')).strip()
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        scheme = urlsplit(target).scheme
        if not scheme or scheme == request.scheme:
            return target
    return ''


class SessionLoginView(LoginView):
    authentication_form = MemberLoginForm
    template_name = 'dashboard/login.html'
    extra_context = {'show_recovery_link': True}
    next_page = 'feed'

    def get_redirect_url(self):
        return safe_next(self.request)


@require_GET
def entry(request):
    return redirect('feed')


@sensitive_post_parameters('password1', 'password2', 'birth_date', 'invite_code')
@never_cache
@require_http_methods(['GET', 'POST'])
def signup(request):
    target = safe_next(request)
    destination = target or reverse('feed')
    if request.user.is_authenticated:
        return HttpResponseRedirect(destination)
    form = SignupForm(request.POST if request.method == 'POST' else None)
    if form.is_valid():
        try:
            with transaction.atomic():
                if 'invite_code' in form.fields:
                    digest = sha256(form.cleaned_data['invite_code'].encode()).hexdigest()
                    now = timezone.now()
                    redeemed = SignupInvite.objects.filter(
                        digest=digest, redeemed_at__isnull=True, expires_at__gt=now,
                    ).update(redeemed_at=now)
                    if not redeemed:
                        form.add_error('invite_code', '사용할 수 없는 초대 코드예요.')
                        return render(request, 'accounts/signup.html', {'form': form, 'next': target})
                user = form.save()
        except IntegrityError:
            if not User.objects.filter(username=form.cleaned_data['username']).exists():
                raise
            form.add_error('username', form.instance.unique_error_message(User, ['username']))
        else:
            login(request, user)
            return HttpResponseRedirect(destination)
    return render(request, 'accounts/signup.html', {'form': form, 'next': target})


@require_GET
@login_required
@ensure_csrf_cookie
def friends_page(request, page, character_id=None):
    if page == 'discover':
        return redirect(reverse('home') + '#recommendations')
    if character_id is not None:
        get_object_or_404(request.user.friendships.only('pk'), character_id=character_id)
    context = {'page': page, 'character_id': character_id}
    if page == 'messages':
        context.update(chat_runtime_context(request.user))
    return render(request, 'accounts/friends.html', context)


def _preference_snapshot(user):
    return {'items': user.shared_preferences, 'revision': user.preference_revision}


@require_http_methods(['GET', 'PUT'])
@never_cache
@ensure_csrf_cookie
@login_required_json
def my_preferences(request):
    if request.method == 'GET':
        return json_response(_preference_snapshot(request.user))

    try:
        body = json.loads(request.body)
    except (ValueError, RecursionError):
        return error(400, 'JSON 형식이 아니에요.')
    if not isinstance(body, dict) or body.keys() != {'items', 'expected_revision'}:
        return error(400, 'items와 expected_revision을 보내 주세요.')
    revision = body['expected_revision']
    if type(revision) is not int or not 0 <= revision < 2**63:
        return error(400, 'expected_revision은 유효한 0 이상의 정수여야 해요.')
    items = body['items']
    try:
        validate_shared_preferences(items)
    except ValidationError as exc:
        return error(400, exc.messages[0])

    with transaction.atomic():
        user = User.objects.select_for_update(no_key=True).only(
            'shared_preferences', 'preference_revision',
        ).get(pk=request.user.pk)
        if revision != user.preference_revision:
            return json_response({
                **_preference_snapshot(user),
                'detail': '취향이 변경됐어요. 최신 내용을 확인한 뒤 다시 시도해 주세요.',
            }, status=409)
        if items != user.shared_preferences:
            user.shared_preferences = items
            user.preference_revision += 1
            user.save(update_fields=['shared_preferences', 'preference_revision'])
        return json_response(_preference_snapshot(user))


def _birthday_snapshot(month, day, shared):
    # Compare form strings with stored integers, including blank dates and unchecked boxes.
    return json.dumps([str(month or ''), str(day or ''), bool(shared)])


@never_cache
@login_required
@ensure_csrf_cookie
@require_http_methods(['GET', 'POST'])
def my_profile(request):
    user = request.user
    section = request.GET.get('section', '')
    if request.method == 'GET' and section == 'settings':
        return settings_page(request)
    form = ProfileForm(instance=user)
    fields = ('birthday_month', 'birthday_day', 'birthday_shared')
    snapshot = _birthday_snapshot(user.birthday_month, user.birthday_day, user.birthday_shared)
    if request.method == 'POST':
        section = 'edit'
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=user.pk)
            data = request.POST.copy()
            before = tuple(getattr(user, key) for key in fields)
            snapshot = _birthday_snapshot(*before)
            original = data.get('birthday_initial')
            submitted = _birthday_snapshot(data.get('birthday_month'), data.get('birthday_day'),
                                           'birthday_shared' in data)
            # A nickname-only edit must not restore the birthday from an older tab.
            unchanged = not any(key in data for key in fields) or submitted == original
            conflict = not unchanged and original != snapshot and submitted != snapshot
            if unchanged or conflict:
                for key, value in zip(fields, before):
                    data[key] = value
            form = ProfileForm(data, instance=user)
            if conflict:
                form.add_error('birthday_shared', '생일 설정이 바뀌어 최신 값으로 불러왔어요. 확인한 뒤 다시 저장해 주세요.')
            elif form.is_valid():
                if before != tuple(form.cleaned_data[key] for key in fields):
                    user.preference_revision += 1
                user.save(update_fields=(*ProfileForm.Meta.fields, 'preference_revision'))
                return redirect('my-profile')
    profile = {
        'section': section if section in ('edit', 'settings', 'preferences', 'memories') else 'overview',
        'username': user.username,
        'nickname': form['nickname'].value() or '',
        'bio': form['bio'].value() or '',
        'birthday_month': form['birthday_month'].value(),
        'birthday_day': form['birthday_day'].value(),
        'birthday_shared': bool(form['birthday_shared'].value()),
        'birthday_initial': snapshot,
        'errors': {field: list(errors) for field, errors in form.errors.items()},
        'preferences': _preference_snapshot(user),
    }
    return render(request, 'accounts/friends.html', {'page': 'me', 'my_profile': profile})
