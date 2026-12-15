from datetime import timedelta
from hashlib import sha256
from unittest.mock import patch

from django.contrib.auth import SESSION_KEY
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from .models import LoginFailures, User


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class LoginLimitTests(TestCase):
    def setUp(self):
        self.member = User.objects.create_user('member', password='test-only')
        self.valid = {'username': self.member.username, 'password': 'test-only'}
        self.invalid = {**self.valid, 'password': 'incorrect'}
        self.now = timezone.now()

    def test_tenth_failure_locks_across_clients_until_the_original_deadline(self):
        failures = LoginFailures.objects.create(user=self.member, count=8)
        with patch('accounts.login_form.timezone.now', return_value=self.now):
            self.assertNotContains(self.client.post('/login/', self.invalid), '연속 실패')
            failures.refresh_from_db()
            self.assertEqual(failures.count, 9)
            self.assertIsNone(failures.locked_until)
            response = Client().post('/login/', self.invalid)
            self.assertContains(response, '10회 연속 실패')
            self.assertContains(response, '15분 후')
        deadline = self.now + timedelta(minutes=15)
        with patch('accounts.login_form.timezone.now', return_value=deadline - timedelta(seconds=1)):
            self.assertContains(self.client.post('/login/', self.valid), '약 1분 후')
            self.assertNotIn(SESSION_KEY, self.client.session)
            failures.refresh_from_db()
            self.assertEqual((failures.count, failures.locked_until), (10, deadline))
        with patch('accounts.login_form.timezone.now', return_value=deadline):
            self.assertRedirects(self.client.post('/login/', self.valid), '/feed/')
        self.assertFalse(LoginFailures.objects.exists())

    def test_tenth_attempt_can_succeed_and_reset_failures(self):
        LoginFailures.objects.create(user=self.member, count=9)
        self.assertRedirects(self.client.post('/login/', self.valid), '/feed/')
        self.assertFalse(LoginFailures.objects.exists())

    def test_expired_lock_restarts_at_one_and_other_accounts_are_independent(self):
        row = LoginFailures.objects.create(user=self.member, count=10, locked_until=self.now - timedelta(seconds=1))
        self.client.post('/login/', self.invalid)
        row.refresh_from_db()
        self.assertEqual((row.count, row.locked_until), (1, None))
        self.client.post('/login/', {'username': 'missing', 'password': 'incorrect'})
        self.client.post('/login/', {'username': 'member', 'password': ''})
        self.assertEqual(list(LoginFailures.objects.values_list('count', flat=True)), [1])

    def test_operator_roles_do_not_accrue_failures(self):
        group = Group.objects.create(name='rules')
        group.permissions.add(Permission.objects.get(content_type__app_label='dashboard', codename='change_dialoguerules'))
        editor = User.objects.create_user('editor', password='test-only')
        editor.groups.add(group)
        publisher = User.objects.create_user('publisher', password='test-only')
        publisher.user_permissions.add(Permission.objects.get(content_type__app_label='world', codename='publish_week'))
        staff = User.objects.create_user('staff', password='test-only', is_staff=True)
        admin = User.objects.create_superuser('admin', password='test-only')
        for operator in (editor, publisher, staff, admin):
            with self.subTest(role=operator.username):
                client = Client()
                client.post('/login/', {**self.invalid, 'username': operator.username})
                self.assertNotIn(SESSION_KEY, client.session)
                self.assertFalse(LoginFailures.objects.filter(user=operator).exists())
                LoginFailures.objects.create(user=operator, count=10, locked_until=self.now + timedelta(minutes=15))
                self.assertRedirects(client.post('/login/', {**self.valid, 'username': operator.username}), '/feed/')
                self.assertFalse(LoginFailures.objects.filter(user=operator).exists())

    def test_password_change_from_existing_session_clears_failures(self):
        self.client.force_login(self.member)
        LoginFailures.objects.create(user=self.member, count=9)
        response = self.client.post('/me/settings/password/', {
            'old_password': self.valid['password'], 'new_password1': 'Mango-Leaf-817!', 'new_password2': 'Mango-Leaf-817!',
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(LoginFailures.objects.exists())

    def test_password_recovery_clears_lock_only_after_success(self):
        self.member.recovery_code_digest = sha256(b'fixture').hexdigest()
        self.member.save(update_fields=['recovery_code_digest'])
        LoginFailures.objects.create(user=self.member, count=10, locked_until=self.now + timedelta(minutes=15))
        data = {'username': 'member', 'new_password1': 'Mango-Leaf-817!', 'new_password2': 'Mango-Leaf-817!'}
        self.client.post('/login/recover/', {**data, 'recovery_code': 'wrong'})
        self.assertTrue(LoginFailures.objects.exists())
        self.assertRedirects(self.client.post('/login/recover/', {**data, 'recovery_code': 'fixture'}), '/login/')
        self.assertFalse(LoginFailures.objects.exists())
