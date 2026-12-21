from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier

from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings

from chat.live import publish_room_events
from chat.models import Friendship
from config.asgi import get_application
from world.models import Character

from .models import User
from .settings_views import RECOVERY_HOLD


ISSUE = '/me/settings/recovery-code/'
RECOVER = '/login/recover/'
SETTINGS = '/me/?section=settings'
PASSWORD = 'Green-plum-679!'
NEW = 'River-window-355!'
HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']


def reset_payload(code, username='recovering', password=NEW):
    return {'username': username, 'recovery_code': code, 'new_password1': password, 'new_password2': password}


@override_settings(PASSWORD_HASHERS=HASHERS)
class PasswordRecoveryTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('recovering', password=PASSWORD)
        self.other = User.objects.create_user('other', password=PASSWORD)
        self.client.force_login(self.owner)
        self.guest = Client(enforce_csrf_checks=True)
        self.guest.get(RECOVER)
        self.csrf = {'HTTP_X_CSRFTOKEN': self.guest.cookies['csrftoken'].value}

    def issue(self):
        response = self.client.post(ISSUE, {'recovery_password': PASSWORD})
        self.assertTemplateUsed(response, 'accounts/recovery_code.html')
        self.assertIn('no-store', response['Cache-Control'])
        code = response.context['code']
        self.assertRegex(code, r'^[A-Za-z0-9_-]{43}$')
        return code

    def test_reloading_or_resubmitting_a_stale_form_preserves_the_latest_code(self):
        def form():
            settings = self.client.get(SETTINGS).context['my_profile']['settings']
            return {'recovery_password': PASSWORD, 'recovery_version': settings['recovery_version']}

        first = form()
        code = self.client.post(ISSUE, first).context['code']
        self.assertRedirects(self.client.post(ISSUE, first), SETTINGS)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.recovery_code_digest, sha256(code.encode()).hexdigest())

        replacement = form()
        latest = self.client.post(ISSUE, replacement).context['code']
        self.assertNotEqual(code, latest)
        for stale in (first, replacement):
            self.assertRedirects(self.client.post(ISSUE, stale), SETTINGS)
        self.assertRedirects(self.guest.post(RECOVER, reset_payload(latest), **self.csrf), '/login/')

    def test_issuance_requires_session_password_and_csrf_and_never_redisplays_code(self):
        self.assertContains(self.guest.get('/login/'), f'href="{RECOVER}"')
        self.assertFalse(self.client.get(SETTINGS).context['my_profile']['settings']['has_recovery_code'])
        self.assertRedirects(self.guest.post(ISSUE, {'recovery_password': PASSWORD}, **self.csrf), '/login/')
        self.assertRedirects(self.client.get(ISSUE), SETTINGS)
        self.assertEqual(self.client.delete(ISSUE).status_code, 405)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.recovery_code_digest, '')
        self.assertEqual(self.client.post(ISSUE, {'recovery_password': 'wrong'}).status_code, 400)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.owner)
        self.assertEqual(csrf.post(ISSUE, {'recovery_password': PASSWORD}).status_code, 403)
        self.assertFalse(User.objects.exclude(recovery_code_digest='').exists())
        code = self.issue()
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.recovery_code_digest, sha256(code.encode()).hexdigest())
        profile = self.client.get(SETTINGS)
        self.assertNotContains(profile, code)
        self.assertNotContains(profile, self.owner.recovery_code_digest)
        self.assertTrue(profile.context['my_profile']['settings']['has_recovery_code'])
        self.assertNotIn(code, str(dict(self.client.session)))
        self.assertEqual(self.guest.post(RECOVER, reset_payload(code)).status_code, 403)
        self.assertRedirects(self.client.post(RECOVER, reset_payload(code)), SETTINGS)
        self.assertTrue(self.other.check_password(PASSWORD))

    def test_false_credentials_are_generic_and_password_errors_preserve_valid_code(self):
        code = self.issue()
        for username, candidate in [('missing', code), ('other', code), ('recovering', 'wrong'), ('bad\x00id', code)]:
            response = self.guest.post(RECOVER, reset_payload(candidate, username=username), **self.csrf)
            self.assertContains(response, '아이디와 복구 코드를 다시 확인해 주세요.', status_code=400)
            self.assertNotIn(code.encode(), response.content)
        for changes in [{'new_password2': 'mismatch'}, {'new_password1': '123', 'new_password2': '123'}]:
            response = self.guest.post(RECOVER, {**reset_payload(code), **changes}, **self.csrf)
            self.assertEqual(response.status_code, 400)
            self.assertIn('new_password2', response.context['form'].errors)
            self.assertNotIn(code.encode(), response.content)
            self.assertNotIn(NEW.encode(), response.content)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password(PASSWORD))
        self.assertEqual(self.owner.recovery_code_digest, sha256(code.encode()).hexdigest())

    def test_password_error_keeps_the_verified_code_out_of_the_page_until_the_retry(self):
        code = self.issue()
        failed = self.guest.post(RECOVER, {**reset_payload(code), 'new_password2': 'mismatch'}, **self.csrf)
        self.assertContains(failed, '복구 코드를 확인했어요.', status_code=400)
        self.assertNotContains(failed, 'name="recovery_code"', status_code=400)
        self.assertNotIn(code, str(dict(self.guest.session)))
        retry = {'new_password1': '123', 'new_password2': '123'}
        self.assertNotContains(self.guest.post(RECOVER, retry, **self.csrf), 'name="recovery_code"', status_code=400)
        self.assertRedirects(self.guest.post(RECOVER, {'new_password1': NEW, 'new_password2': NEW}, **self.csrf), '/login/')
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password(NEW))
        self.assertEqual(self.owner.recovery_code_digest, '')
        self.assertTrue(self.other.check_password(PASSWORD))
        replay = self.guest.post(RECOVER, {'new_password1': PASSWORD, 'new_password2': PASSWORD}, **self.csrf)
        self.assertContains(replay, 'name="recovery_code"', status_code=400)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password(NEW))

    def test_verified_code_is_dropped_by_expiry_rotation_and_a_fresh_start(self):
        only_passwords = {'new_password1': NEW, 'new_password2': NEW}

        def verify(code):
            self.guest.post(RECOVER, {**reset_payload(code), 'new_password2': 'mismatch'}, **self.csrf)

        code = self.issue()
        verify(code)
        session = self.guest.session
        session[RECOVERY_HOLD] = {**session[RECOVERY_HOLD], 'until': 0}
        session.save()
        expired = self.guest.post(RECOVER, only_passwords, **self.csrf)
        self.assertContains(expired, '복구 코드 확인이 만료됐어요.', status_code=400)
        self.assertContains(expired, 'name="recovery_code"', status_code=400)
        verify(code)
        self.issue()
        self.assertContains(self.guest.post(RECOVER, only_passwords, **self.csrf), '만료됐어요.', status_code=400)
        code = self.issue()
        verify(code)
        self.assertContains(self.guest.get(RECOVER), 'name="recovery_code"')
        self.assertEqual(self.guest.post(RECOVER, only_passwords, **self.csrf).status_code, 400)
        verify(code)
        wrong = self.guest.post(RECOVER, reset_payload('wrong'), **self.csrf)
        self.assertContains(wrong, '아이디와 복구 코드를 다시 확인해 주세요.', status_code=400)
        self.assertEqual(self.guest.post(RECOVER, only_passwords, **self.csrf).status_code, 400)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password(PASSWORD))

    def test_rotation_reset_replay_and_existing_sessions(self):
        first, second = self.issue(), self.issue()
        self.assertNotEqual(first, second)
        expired = self.guest.post(RECOVER, reset_payload(first), **self.csrf)
        self.assertContains(expired, '아이디와 복구 코드를 다시 확인해 주세요.', status_code=400)
        response = self.guest.post(RECOVER, reset_payload(second), follow=True, **self.csrf)
        self.assertContains(response, '새 비밀번호로 로그인해 주세요.')
        self.assertNotIn(SESSION_KEY, self.guest.session)
        self.assertEqual(self.client.get(SETTINGS).status_code, 302)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.recovery_code_digest, '')
        self.assertFalse(self.owner.check_password(PASSWORD))
        self.assertTrue(self.owner.check_password(NEW))
        self.assertEqual(self.guest.post(RECOVER, reset_payload(second), **self.csrf).status_code, 400)

    def test_signed_in_password_change_revokes_recovery_code(self):
        code = self.issue()
        self.assertRedirects(self.client.post('/me/settings/password/', {
            'old_password': PASSWORD, 'new_password1': NEW, 'new_password2': NEW,
        }), SETTINGS)
        self.assertEqual(self.guest.post(RECOVER, reset_payload(code), **self.csrf).status_code, 400)


@override_settings(PASSWORD_HASHERS=HASHERS)
class RecoveryCodeConcurrencyTests(TransactionTestCase):
    def test_two_redemptions_apply_only_one_new_password(self):
        owner = User.objects.create_user('recovering', password=PASSWORD)
        self.client.force_login(owner)
        code = self.client.post(ISSUE, {'recovery_password': PASSWORD}).context['code']
        gate = Barrier(2, timeout=10)

        def redeem(password):
            try:
                guest = Client()
                gate.wait()
                response = guest.post(RECOVER, reset_payload(code, password=password))
                return response.status_code, password
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = dict(pool.map(redeem, ('Mercury-map-473!', 'Peach-cloud-842!')))
        self.assertEqual(set(outcomes), {302, 400})
        owner.refresh_from_db()
        self.assertTrue(owner.check_password(outcomes[302]))
        self.assertFalse(owner.check_password(outcomes[400]))
        self.assertEqual(owner.recovery_code_digest, '')


@override_settings(
    PASSWORD_HASHERS=HASHERS, ALLOWED_HOSTS=['testserver'],
    CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
)
class OpenSocketRevocationTests(TransactionTestCase):
    def setUp(self):
        owner = User.objects.create_user('recovering', password=PASSWORD)
        self.room = Friendship.objects.create(user=owner, character=Character.objects.create(name='서윤', age=23))
        self.client.force_login(owner)
        self.code = self.client.post(ISSUE, {'recovery_password': PASSWORD}).context['code']
        self.device = Client()
        self.device.force_login(owner)

    def socket(self, client):
        cookie = client.cookies[settings.SESSION_COOKIE_NAME].output(header='').strip().encode()
        return WebsocketCommunicator(get_application(), f'/ws/chat/{self.room.pk}/',
                                     headers=[(b'origin', b'http://testserver'), (b'cookie', cookie)])

    async def verify_revocation(self, revoke):
        socket = self.socket(self.device)
        self.assertTrue((await socket.connect())[0])
        try:
            event = {'type': 'typing.stop'}
            await sync_to_async(publish_room_events)(self.room.pk, [event])
            self.assertEqual(await socket.receive_json_from(), event)
            await sync_to_async(revoke)()
            await sync_to_async(publish_room_events)(self.room.pk, [event])
            frame = await socket.receive_output()
            self.assertEqual((frame['type'], frame.get('code')), ('websocket.close', 4401))
        finally:
            await socket.disconnect()

    async def test_existing_socket_revoked_by_reset_and_new_login_still_delivers(self):
        def recover():
            self.assertEqual(Client().post(RECOVER, reset_payload(self.code)).status_code, 302)

        await self.verify_revocation(recover)
        self.assertTrue(await sync_to_async(self.device.login)(username='recovering', password=NEW))
        fresh = self.socket(self.device)
        self.assertTrue((await fresh.connect())[0])
        try:
            event = {'type': 'typing.stop'}
            await sync_to_async(publish_room_events)(self.room.pk, [event])
            self.assertEqual(await fresh.receive_json_from(), event)
        finally:
            await fresh.disconnect()

    async def test_existing_socket_revoked_by_logout(self):
        await self.verify_revocation(self.device.logout)

    async def test_existing_socket_revoked_by_withdrawal(self):
        def withdraw():
            self.assertEqual(self.client.post('/me/settings/withdraw/', {
                'current_password': PASSWORD, 'confirmation': 'withdraw',
            }).status_code, 302)

        await self.verify_revocation(withdraw)
