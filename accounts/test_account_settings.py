from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import SESSION_KEY
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.db import connections, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from chat.models import (
    BirthdayGreeting, DailyChatUsage, Friendship, Message, PersonalPostReaction, ProactiveClaim, ProactiveDelivery,
    ReplyBubble, ReplyPlan,
)
from memory.models import Memory, MemoryJob, RoomMemoryState
from world.models import Character, FeedLike, FeedPost, PostPhoto, PublicationWeek

from .models import PersonalPost, SignupInvite, User, WithdrawnPhoto
from .private_photos import normalize_photo, private_storage
from .test_personal_posts import sample_photo
from .withdrawal import delete_locked_account


SETTINGS = '/me/?section=settings'
PASSWORD = '/me/settings/password/'
WITHDRAW = '/me/settings/withdraw/'
ALERT = '/me/settings/usage-alert/'
OLD = 'Plum-tree-947!'
NEW = 'Glass-river-628!'
CONFIRMED = {'current_password': OLD, 'confirmation': 'withdraw'}
HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']


@override_settings(PASSWORD_HASHERS=HASHERS)
class AccountSettingsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('member', password=OLD)
        self.client.force_login(self.user)

    def test_reauthentication_csrf_and_methods(self):
        guest = Client()
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        for path in (PASSWORD, WITHDRAW, ALERT):
            with self.subTest(path=path):
                # A failed action leaves this address in the browser: opening it again must show a page and do nothing.
                self.assertRedirects(csrf.get(path), SETTINGS)
                self.assertEqual(csrf.head(path).status_code, 302)
                self.assertRedirects(guest.get(path), '/me/?section=settings', target_status_code=302)
                self.assertEqual(self.client.put(path).status_code, 405)
                self.assertRedirects(guest.post(path), '/login/', fetch_redirect_response=False)
                self.assertEqual(csrf.post(path, CONFIRMED).status_code, 403)
        csrf.get(SETTINGS)
        self.assertEqual(csrf.post(ALERT, {'usage_time_alert': 'off'},
                                   HTTP_X_CSRFTOKEN=csrf.cookies['csrftoken'].value).status_code, 302)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_password_check_validators_and_other_sessions(self):
        previous = Client()
        previous.force_login(self.user)
        form = {'old_password': OLD, 'new_password1': NEW, 'new_password2': NEW}
        for changes, field in [
            ({'old_password': 'wrong'}, 'old_password'), ({'new_password2': 'different'}, 'new_password2'),
            ({'new_password1': '123', 'new_password2': '123'}, 'new_password2'),
        ]:
            response = self.client.post(PASSWORD, {**form, **changes})
            self.assertEqual(response.status_code, 400)
            self.assertIn(field, response.context['my_profile']['settings']['errors'])
            for password in (OLD, NEW):
                self.assertNotIn(password.encode(), response.content)
        response = self.client.post(PASSWORD, form, follow=True)
        self.assertEqual(response.redirect_chain, [(SETTINGS, 302)])
        self.assertIn('비밀번호를 변경했어요.', response.context['my_profile']['settings']['notices'])
        self.assertIn(SESSION_KEY, self.client.session)
        self.assertEqual(previous.get(SETTINGS).status_code, 302)
        self.assertFalse(Client().login(username=self.user.username, password=OLD))
        self.assertTrue(Client().login(username=self.user.username, password=NEW))

    def test_settings_reflect_consent_and_reminder_changes_only_for_signed_in_user(self):
        other = User.objects.create_user('other', password=OLD)
        page = self.client.get(SETTINGS)
        self.assertIn('no-store', page['Cache-Control'])
        info = page.context['my_profile']['settings']
        self.assertIsNone(info['consent_date'])
        self.assertTrue(info['usage_time_alert'])
        self.assertIn('OpenAI', info['ai_notice'])
        now = timezone.now()
        User.objects.filter(pk=self.user.pk).update(agreed_at=now)
        for value, expected in [('off', False), ('on', True)]:
            response = self.client.post(ALERT, {'user_id': other.pk, 'usage_time_alert': value}, follow=True)
            info = response.context['my_profile']['settings']
            self.assertEqual(info['consent_date'], timezone.localdate(now).isoformat())
            self.assertIs(info['usage_time_alert'], expected)
            self.assertEqual(info['notices'], ['쉬어 가기 알림 설정을 저장했어요.'])
        self.assertEqual(self.client.post(ALERT, {}).status_code, 400)
        other.refresh_from_db()
        self.assertTrue(other.usage_time_alert)
        self.assertTrue(other.check_password(OLD))

    def test_withdraw_requires_password_and_exact_confirmation(self):
        self.client.force_login(self.user)
        for data, field in [
            ({'current_password': OLD}, 'confirmation'), ({**CONFIRMED, 'confirmation': 'false'}, 'confirmation'),
            ({**CONFIRMED, 'confirmation': ['off', 'withdraw']}, 'confirmation'),
            ({'confirmation': 'withdraw'}, 'current_password'), ({**CONFIRMED, 'current_password': NEW}, 'current_password'),
        ]:
            response = self.client.post(WITHDRAW, data)
            self.assertEqual(response.status_code, 400)
            self.assertIn(field, response.context['my_profile']['settings']['errors'])
            self.assertNotIn(OLD.encode(), response.content)
            self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.assertIn(SESSION_KEY, self.client.session)

    @override_settings(INVITE_ONLY=True)
    def test_redeemed_invite_stays_spent_after_withdrawal(self):
        invite = SignupInvite.objects.create(digest=sha256(b'one-use').hexdigest(), expires_at=timezone.now() + timedelta(days=1))
        self.client.logout()
        form = {'username': 'invited', 'birth_date': '2000-02-18', 'agree': 'on',
                'password1': OLD, 'password2': OLD, 'invite_code': 'one-use'}
        self.assertEqual(self.client.post('/signup/', form).status_code, 302)
        self.assertTrue(self.client.get(SETTINGS).context['my_profile']['settings']['invite_only'])
        self.assertRedirects(self.client.post(WITHDRAW, CONFIRMED), '/login/')
        self.assertFalse(User.objects.filter(username='invited').exists())
        invite.refresh_from_db()
        self.assertIsNotNone(invite.redeemed_at)
        self.assertContains(self.client.post('/signup/', form), '사용할 수 없는 초대 코드')


@override_settings(PASSWORD_HASHERS=HASHERS)
class AccountWithdrawalTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(PRIVATE_PHOTO_ROOT=root / 'private', MEDIA_ROOT=root / 'media'))
        for field in (Message._meta.get_field('user_photo'), PersonalPost._meta.get_field('photo')):
            self.enterContext(patch.object(field, 'storage', private_storage))
        self.enterContext(patch('accounts.withdrawal.user_photo_storage', return_value=private_storage))
        self.enterContext(patch.object(PostPhoto._meta.get_field('image'), 'storage', FileSystemStorage(root / 'world')))
        self.owner = User.objects.create_user('leaving', password=OLD)
        self.other = User.objects.create_user('staying', password=NEW)
        self.client.force_login(self.owner)
        self.person = Character.objects.create(name='서윤', age=23)
        self.room = Friendship.objects.create(user=self.owner, character=self.person)
        self.message = Message.objects.create(room=self.room, sender='user', user_photo=normalize_photo(sample_photo()))
        self.post = PersonalPost.objects.create(owner=self.owner, photo=normalize_photo(sample_photo()))

    def test_cascade_removes_only_owned_graph_and_private_files(self):
        other_device = Client()
        other_device.force_login(self.owner)
        now = timezone.now()
        peer = Friendship.objects.create(user=self.other, character=self.person)
        peer_message = Message.objects.create(room=peer, sender='user', user_photo=normalize_photo(sample_photo()))
        peer_post = PersonalPost.objects.create(owner=self.other, photo=normalize_photo(sample_photo()))
        art = PostPhoto.objects.create(key='cover', character=self.person, image=sample_photo())
        week = PublicationWeek.objects.create(start=timezone.localdate(now))
        world_post = FeedPost.objects.create(week=week, character=self.person, approved_by=self.owner, photo=art,
                                             publish_at=now, published_at=now, state='published', caption='공개 소식')
        FeedLike.objects.create(user=self.owner, post=world_post)
        peer_like = FeedLike.objects.create(user=self.other, post=world_post)
        DailyChatUsage.objects.create(user=self.owner, day=week.start, sent=2)
        Message.objects.create(room=self.room, sender='user', source_post=world_post)
        Message.objects.create(room=self.room, sender='character', source_personal_post=self.post)
        PersonalPostReaction.objects.create(post=self.post, photo_description='테스트 사진')
        RoomMemoryState.objects.create(room=self.room, enabled=True)
        memory = Memory.objects.create(source=self.message, kind='schedule', text='테스트 일정')
        MemoryJob.objects.create(message=self.message)
        ProactiveClaim.objects.create(schedule=memory, day=week.start, inbound_through=self.message.pk)
        ProactiveDelivery.objects.create(user=self.owner, room=self.room, day=week.start, sent_at=now)
        BirthdayGreeting.objects.create(user=self.owner, character=self.person, year=now.year)
        plan = ReplyPlan.objects.create(room=self.room, trigger_message=self.message, read_at=now, typing_at=now, reply_at=now)
        ReplyBubble.objects.create(plan=plan, position=0, text='테스트 답장')
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(WITHDRAW, {**CONFIRMED, 'user_id': self.other.pk}, follow=True)
            self.assertContains(response, '회원 탈퇴가 완료됐어요.')
            self.assertEqual(response.redirect_chain, [('/login/', 302)])
            for field in [self.message.user_photo, self.post.photo]:
                self.assertTrue(field.storage.exists(field.name))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertRedirects(other_device.get(SETTINGS), '/login/?next=/me/%3Fsection%3Dsettings')
        for field in (self.message.user_photo, self.post.photo):
            self.assertFalse(field.storage.exists(field.name))
        for field in (art.image, peer_message.user_photo, peer_post.photo):
            self.assertTrue(field.storage.exists(field.name))
        self.assertEqual(list(User.objects.values_list('pk', flat=True)), [self.other.pk])
        self.assertEqual(list(Friendship.objects.values_list('pk', flat=True)), [peer.pk])
        self.assertEqual(list(Message.objects.values_list('pk', flat=True)), [peer_message.pk])
        self.assertEqual(list(PersonalPost.objects.values_list('pk', flat=True)), [peer_post.pk])
        self.assertEqual(list(FeedLike.objects.values_list('pk', flat=True)), [peer_like.pk])
        for model in (PersonalPostReaction, RoomMemoryState, Memory, MemoryJob, ProactiveClaim, ProactiveDelivery,
                      BirthdayGreeting, DailyChatUsage, ReplyPlan, ReplyBubble, WithdrawnPhoto):
            self.assertFalse(model.objects.exists(), model.__name__)
        world_post.refresh_from_db()
        self.assertIsNone(world_post.approved_by_id)
        self.assertEqual((world_post.character_id, world_post.photo_id), (self.person.pk, art.pk))

    def test_rollback_preserves_references_and_uploads(self):
        with self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            delete_locked_account(User.objects.select_for_update().get(pk=self.owner.pk))
            transaction.set_rollback(True)
        for model, field in ((self.message, 'user_photo'), (self.post, 'photo')):
            name = getattr(model, field).name
            model.refresh_from_db()
            self.assertEqual(getattr(model, field).name, name)
            self.assertTrue(private_storage.exists(name))
        self.assertFalse(WithdrawnPhoto.objects.exists())

    def test_storage_failure_keeps_retry_key_and_shared_file_survives(self):
        PersonalPost.objects.create(owner=self.other, photo=self.post.photo.name)
        with patch.object(private_storage, 'delete', side_effect=OSError('storage unavailable')), \
                self.assertLogs('accounts.withdrawal', level='ERROR'), self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.client.post(WITHDRAW, CONFIRMED), '/login/')
        self.assertEqual(list(WithdrawnPhoto.objects.values_list('name', flat=True)), [self.message.user_photo.name])
        call_command('retry_withdrawn_photos')
        call_command('retry_withdrawn_photos')
        self.assertFalse(WithdrawnPhoto.objects.exists())
        self.assertFalse(private_storage.exists(self.message.user_photo.name))
        self.assertTrue(private_storage.exists(self.post.photo.name))

    def test_photo_worker_retries_failed_friend_and_post_deletions(self):
        names = {self.message.user_photo.name, self.post.photo.name}
        with patch.object(private_storage, 'delete', side_effect=OSError('storage unavailable')), \
                self.assertLogs('accounts.withdrawal', level='ERROR'), self.captureOnCommitCallbacks(execute=True):
            self.room.delete()
            self.post.delete()
        self.assertEqual(set(WithdrawnPhoto.objects.values_list('name', flat=True)), names)
        with patch('world.management.commands.run_photo_worker.drain'), \
                patch('world.management.commands.run_photo_worker.close_old_connections'):
            call_command('run_photo_worker', once=True)
        self.assertFalse(WithdrawnPhoto.objects.exists())
        self.assertFalse(any(private_storage.exists(name) for name in names))


@override_settings(PASSWORD_HASHERS=HASHERS)
class WithdrawalConcurrencyTests(TransactionTestCase):
    def test_busy_room_can_finish_before_withdrawal_retries(self):
        user = User.objects.create_user('busy-owner', password=OLD)
        room = Friendship.objects.create(user=user, character=Character.objects.create(name='도현', age=23))
        client = Client()
        client.force_login(user)

        def submit():
            try:
                return client.post(WITHDRAW, CONFIRMED)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
            Friendship.objects.select_for_update().get(pk=room.pk)
            response = pool.submit(submit).result(timeout=10)
            self.assertEqual(response.status_code, 409)
            self.assertTrue(User.objects.filter(pk=user.pk).exists())
            Message.objects.create(room=room, sender='character', text='테스트 답장')
        self.assertRedirects(client.post(WITHDRAW, CONFIRMED), '/login/')
        self.assertFalse(Message.objects.filter(room=room).exists())
