from datetime import timedelta
from math import ceil

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from .models import LoginFailures, User


def is_operator(user):
    return (user.is_staff or user.is_superuser or user.has_perm('world.publish_week')
            or user.has_perm('dashboard.change_dialoguerules'))


class MemberLoginForm(AuthenticationForm):
    failure_limit = 10
    cooldown = timedelta(minutes=5)
    wait_minutes = None

    @sensitive_variables()
    def clean(self):
        username = self.cleaned_data.get('username')
        if not username or not self.cleaned_data.get('password'):
            return super().clean()

        # Serialize attempts per account, even when there is no failure row yet.
        with transaction.atomic():
            user = User.objects.select_for_update(no_key=True).filter(username=username, is_active=True).first()
            if not user:
                return super().clean()
            if is_operator(user):
                cleaned = super().clean()
                # A newly promoted operator may still have a member lock.
                LoginFailures.objects.filter(user=user).delete()
                return cleaned

            failures = LoginFailures.objects.filter(user=user).first()
            now = timezone.now()
            if failures and failures.locked_until:
                if failures.locked_until > now:
                    self.wait_minutes = ceil((failures.locked_until - now).total_seconds() / 60)
                    raise self.get_invalid_login_error()
                failures.count = 0
                failures.locked_until = None

            try:
                cleaned = super().clean()
            except forms.ValidationError as error:
                if error.code != 'invalid_login':
                    raise
                failures = failures or LoginFailures(user=user)
                failures.count += 1
                if failures.count >= self.failure_limit:
                    failures.locked_until = timezone.now() + self.cooldown
                    self.wait_minutes = ceil(self.cooldown.total_seconds() / 60)
                failures.save()
                # Raising inside atomic() would roll back the increment.
                self.add_error(None, error)
                return self.cleaned_data
            if failures:
                failures.delete()
            return cleaned
