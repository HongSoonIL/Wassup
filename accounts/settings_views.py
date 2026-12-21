from functools import wraps
from hashlib import sha256
from secrets import token_urlsafe

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm, UsernameField
from django.core.exceptions import ValidationError
from django.core.signing import Signer
from django.db import OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_POST, require_http_methods
from psycopg.errors import LockNotAvailable

from .forms import AI_DATA_USE
from .models import LoginFailures, User
from .withdrawal import delete_locked_account

RECOVERY_HOLD = 'verified_recovery'
RECOVERY_HOLD_SECONDS = 600


def recovery_version(user):
    # Bind each form to the current code without putting the stored digest in the page.
    return Signer(salt='accounts.recovery-version').signature(f'{user.pk}:{user.recovery_code_digest}')


def settings_page(request, *, panel='', errors=None, status=200):
    user = request.user
    profile = {
        'section': 'settings',
        'username': user.username,
        'settings': {
            'panel': panel,
            'errors': errors or {},
            'notices': [str(message) for message in messages.get_messages(request)],
            'usage_time_alert': user.usage_time_alert,
            'consent_date': timezone.localdate(user.agreed_at).isoformat() if user.agreed_at else None,
            'ai_notice': AI_DATA_USE,
            'invite_only': settings.INVITE_ONLY,
            'has_recovery_code': bool(user.recovery_code_digest),
            'recovery_version': recovery_version(user),
        },
    }
    return render(request, 'accounts/friends.html', {'page': 'me', 'my_profile': profile}, status=status)


def back_to_settings():
    return redirect(reverse('my-profile', query={'section': 'settings'}))


def settings_action(view):
    # An error leaves the action's address in the browser, so opening it again leads back to the settings.
    post_only = require_POST(view)

    @wraps(view)
    def guarded(request, *args, **kwargs):
        if request.method in ('GET', 'HEAD'):
            return back_to_settings()
        return post_only(request, *args, **kwargs)
    return guarded


@sensitive_variables()
@sensitive_post_parameters()
@never_cache
@settings_action
@login_required(redirect_field_name=None)
def change_password(request):
    with transaction.atomic():
        user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk)
        form = PasswordChangeForm(user, request.POST)
        if not form.is_valid():
            return settings_page(request, panel='password', errors=form.errors, status=400)
        form.save(commit=False)
        user.recovery_code_digest = ''
        user.save(update_fields=['password', 'recovery_code_digest'])
        LoginFailures.objects.filter(user=user).delete()
    update_session_auth_hash(request, user)
    messages.success(request, '비밀번호를 변경했어요.')
    return back_to_settings()


@sensitive_variables()
@sensitive_post_parameters()
@never_cache
@settings_action
@login_required(redirect_field_name=None)
def issue_recovery_code(request):
    with transaction.atomic():
        user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk)
        password = request.POST.get('recovery_password')
        if not password or not user.check_password(password):
            return settings_page(request, panel='recovery', status=400, errors={
                'recovery_password': ['현재 비밀번호를 다시 확인해 주세요.'],
            })
        # WebKit can replay the POST on reload. Check under the same lock as the rotation.
        expected = request.POST.get('recovery_version')
        if expected is not None and not constant_time_compare(expected, recovery_version(user)):
            messages.info(request, '복구 코드가 변경됐어요. 가장 최근에 발급받은 코드를 사용해 주세요.')
            return back_to_settings()
        code = token_urlsafe(32)
        user.recovery_code_digest = sha256(code.encode()).hexdigest()
        user.save(update_fields=['recovery_code_digest'])
    return render(request, 'accounts/recovery_code.html', {'code': code})


@sensitive_variables()
@sensitive_post_parameters()
@never_cache
@require_http_methods(['GET', 'POST'])
def recover_password(request):
    # Read once: only a password error after a verified code puts it back, so every other outcome starts over.
    held = request.session.pop(RECOVERY_HOLD, None)
    if request.user.is_authenticated:
        return back_to_settings()
    if request.method == 'GET':
        return render(request, 'accounts/recover.html', {'form': SetPasswordForm(None)})
    now = timezone.now().timestamp()
    if 'recovery_code' in request.POST:
        try:
            username = UsernameField(max_length=User._meta.get_field('username').max_length).clean(request.POST.get('username'))
        except ValidationError:
            username = ''
        digest = sha256(request.POST['recovery_code'].strip().encode()).hexdigest()
        lookup, until = {'username': username}, now + RECOVERY_HOLD_SECONDS
        failure = '아이디와 복구 코드를 다시 확인해 주세요.'
    else:
        # The verified form has no code field: the code stays out of the page and is resumed from the session.
        username, failure = '', '복구 코드 확인이 만료됐어요. 아이디와 복구 코드를 다시 입력해 주세요.'
        if not held or held['until'] < now:
            return render(request, 'accounts/recover.html', {
                'form': SetPasswordForm(None), 'verification_error': failure,
            }, status=400)
        digest, until, lookup = held['digest'], held['until'], {'pk': held['user']}
    with transaction.atomic():
        # A concurrent reset or rotation changes the predicate before a waiting request acquires this lock.
        user = User.objects.select_for_update().filter(is_active=True, recovery_code_digest=digest, **lookup).first()
        if not user:
            return render(request, 'accounts/recover.html', {
                'form': SetPasswordForm(None), 'username': username, 'verification_error': failure,
            }, status=400)
        form = SetPasswordForm(user, request.POST)
        if not form.is_valid():
            request.session[RECOVERY_HOLD] = {'user': user.pk, 'digest': digest, 'until': until}
            return render(request, 'accounts/recover.html', {'form': form, 'verified_username': user.username}, status=400)
        form.save(commit=False)
        user.recovery_code_digest = ''
        user.save(update_fields=['password', 'recovery_code_digest'])
        LoginFailures.objects.filter(user=user).delete()
    messages.success(request, '비밀번호를 재설정했어요. 새 비밀번호로 로그인해 주세요.')
    return redirect('login')


@never_cache
@settings_action
@login_required(redirect_field_name=None)
def set_usage_alert(request):
    value = request.POST.get('usage_time_alert')
    if value not in ('on', 'off'):
        return settings_page(request, errors={'usage_time_alert': ['알림 설정을 다시 선택해 주세요.']}, status=400)
    User.objects.filter(pk=request.user.pk).update(usage_time_alert=value == 'on')
    messages.success(request, '쉬어 가기 알림 설정을 저장했어요.')
    return back_to_settings()


@sensitive_variables()
@sensitive_post_parameters()
@never_cache
@settings_action
@login_required(redirect_field_name=None)
def withdraw_account(request):
    try:
        with transaction.atomic():
            user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk)
            errors = {}
            if request.POST.getlist('confirmation') != ['withdraw']:
                errors['confirmation'] = ['계정과 개인 기록의 영구 삭제에 동의해 주세요.']
            password = request.POST.get('current_password')
            if not password or not user.check_password(password):
                errors['current_password'] = ['현재 비밀번호를 다시 확인해 주세요.']
            if errors:
                return settings_page(request, panel='withdraw', errors=errors, status=400)
            delete_locked_account(user)
    except OperationalError as exc:
        if not isinstance(exc.__cause__, LockNotAvailable):
            raise
        return settings_page(request, panel='withdraw', status=409, errors={
            'withdraw': ['대화나 게시물을 처리하고 있어요. 잠시 후 탈퇴를 다시 시도해 주세요.'],
        })
    logout(request)
    messages.success(request, '회원 탈퇴가 완료됐어요.')
    return redirect('login')
