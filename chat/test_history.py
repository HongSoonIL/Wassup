from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import PersonalPost, WithdrawnPhoto
from memory import extraction
from memory.models import Memory, MemoryJob, RoomMemoryState
from world.models import Character, FeedLike, FeedPost, PublicationWeek

from .models import BirthdayGreeting, DailyChatUsage, Friendship, Message, PersonalPostReaction, ProactiveClaim, ProactiveDelivery, ReplyBubble
from .replies import accept_message, dispatch_due, prepare_next_reply
from .test_proactive import CHANNELS
from .test_user_photos import upload


def revision(value):
    return {'X-Chat-History-Revision': str(value)}


class Fixtures:
    def setUp(self):
        self.owner = get_user_model().objects.create_user('history-owner', shared_preferences=['커피'])
        self.other = get_user_model().objects.create_user('history-other')
        self.character = Character.objects.create(name='도현', age=23)
        self.room = Friendship.objects.create(user=self.owner, character=self.character, proactive_enabled=True,
                                              proactive_revision=2)
        self.state = RoomMemoryState.objects.create(room=self.room, enabled=True, results_enabled=True, revision=4)
        self.base = f'/api/rooms/{self.room.pk}/'
        self.client.force_login(self.owner)

    def clear(self, expected=0):
        return self.client.delete(self.base + 'history/', headers=revision(expected))


@override_settings(CHANNEL_LAYERS=CHANNELS, CHAT_DAILY_MESSAGE_LIMIT=3)
class RoomHistoryTests(Fixtures, TestCase):
    def test_clear_erases_room_content_and_keeps_relationship_and_account_data(self):
        now = timezone.now()
        self.room.support_until = now + timedelta(minutes=5)
        self.room.save(update_fields=['support_until'])
        other_room = Friendship.objects.create(user=self.owner, character=Character.objects.create(name='서윤', age=22))
        other_message = other_room.messages.create(sender='user', text='다른 방에서 유지할 메시지')
        RoomMemoryState.objects.create(room=other_room, enabled=True, revision=3)
        other_memory = Memory.objects.create(source=other_message, kind='preference', text='유지할 기억')
        peer_room = Friendship.objects.create(user=self.other, character=self.character)
        peer_message = peer_room.messages.create(sender='user', text='타인 대화')

        def private_upload(url, color):
            photo = self.client.post(url, {'photo': upload(color)})
            self.assertEqual(photo.status_code, 201)
            return photo.json()

        self.enterContext(override_settings(PRIVATE_PHOTO_ROOT=Path(self.enterContext(TemporaryDirectory()))))
        photo_id = private_upload(self.base + 'messages/', 'red')['id']
        photo_path = Path(Message.objects.get(pk=photo_id).user_photo.path)
        photo_url = self.base + f'messages/{photo_id}/photo/'
        self.assertTrue(photo_path.exists())
        post_id = private_upload('/api/me/posts/', 'blue')['post']['id']
        post = PersonalPost.objects.get(pk=post_id)
        post_path = Path(post.photo.path)
        quoted = self.room.messages.create(sender='character', text='게시물에 대한 대화', source_personal_post=post)
        reaction = PersonalPostReaction.objects.create(post=post, status='sent', photo_description='삭제할 사진 해석')
        public_post = FeedPost.objects.create(character=self.character, caption='유지할 공개 게시물', publish_at=now,
                                             week=PublicationWeek.objects.create(start=now.date()))
        like = FeedLike.objects.create(user=self.owner, post=public_post)
        source = accept_message(self.room.pk, '통계 시험 기억해 줘')
        plan = source.reply_plans.get()
        bubble = ReplyBubble.objects.create(plan=plan, position=0, text='삭제할 답장')
        job = MemoryJob.objects.get(message=source)
        memory = Memory.objects.create(source=source, kind='schedule', text='삭제할 시험', event_date=now.date())
        claim = ProactiveClaim.objects.create(schedule=memory, day=now.date(), inbound_through=source.pk, token=uuid4())
        delivery = ProactiveDelivery.objects.create(user=self.owner, room=self.room, day=now.date(), sent_at=now)
        birthday = BirthdayGreeting.objects.create(user=self.owner, character=self.character, year=now.year,
                                                  token=uuid4(), lease_until=now + timedelta(minutes=1))
        prior_greeting = BirthdayGreeting.objects.create(user=self.owner, character=self.character, year=now.year - 1,
                                                        sent_at=now - timedelta(days=365))
        self.assertEqual(self.client.get(self.base + 'history/').json(), {'history_revision': 0})
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.clear().json(), {'history_revision': 1})
        self.assertFalse(photo_path.exists())
        self.assertFalse(WithdrawnPhoto.objects.exists())
        self.assertEqual(self.client.get(photo_url).status_code, 404)
        self.assertTrue(post_path.exists())
        self.assertTrue(FeedLike.objects.filter(pk=like.pk).exists())
        self.assertTrue(FeedPost.objects.filter(pk=public_post.pk).exists())
        self.assertTrue(PersonalPost.objects.filter(pk=post.pk).exists())
        for removed in (quoted, source, plan, bubble, job, memory, claim, birthday):
            self.assertFalse(type(removed).objects.filter(pk=removed.pk).exists(), type(removed).__name__)
        for preserved in (other_message, other_memory, peer_message, prior_greeting):
            preserved.refresh_from_db()
        delivery.refresh_from_db()
        self.assertIsNone(delivery.room_id)
        reaction.refresh_from_db()
        self.assertEqual((reaction.status, reaction.photo_description), ('sent', ''))
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.shared_preferences, ['커피'])
        self.room.refresh_from_db()
        self.assertEqual((self.room.proactive_enabled, self.room.proactive_revision, self.room.support_until), (True, 2, None))
        self.assertEqual(self.client.get(self.base + 'memories/').json(),
                         {'enabled': True, 'results_enabled': True, 'revision': 5, 'memories': []})
        self.assertEqual(self.client.patch(self.base + 'memories/', {'enabled': False, 'expected_revision': 4},
                                           content_type='application/json').status_code, 409)
        page = self.client.get(self.base + 'messages/').json()
        self.assertEqual((page['messages'], page['history_revision'], page['typing_until']), ([], 1, None))
        friend = next(item for item in self.client.get('/api/friends/').json()['friends'] if item['room_id'] == self.room.pk)
        self.assertEqual((friend['last_message'], friend['unread_count']), (None, 0))

    def test_retry_preserves_new_messages_and_legacy_quota(self):
        self.room.messages.create(sender='user', text='카운터 이전에 보낸 메시지')
        other_room = Friendship.objects.create(user=self.owner, character=Character.objects.create(name='서윤', age=22))
        self.assertEqual(self.clear().status_code, 200)
        self.assertEqual(DailyChatUsage.objects.get(pk=self.owner.pk).sent, 1)
        url = self.base + 'messages/'
        text = {'text': '새로 시작한 대화'}
        self.assertEqual(self.client.post(url, text, content_type='application/json').status_code, 409)
        json_request = {'content_type': 'application/json'}
        key = str(uuid4())
        headers = {**revision(1), 'Idempotency-Key': key}
        sent = self.client.post(url, text, headers=headers, **json_request)
        self.assertEqual(sent.status_code, 201)
        self.assertEqual(self.client.post(url, text, headers=headers, **json_request).json(), sent.json())
        self.assertEqual(self.client.post(url, text, headers={**revision(0), 'Idempotency-Key': key}, **json_request).status_code, 409)
        self.assertEqual(self.clear().json(), {'history_revision': 1})
        self.assertEqual(self.room.messages.get().pk, sent.json()['id'])
        other_url = f'/api/rooms/{other_room.pk}/messages/'
        self.assertEqual(self.client.post(other_url, text, **json_request).status_code, 201)
        self.assertEqual(self.client.post(other_url, text, **json_request).status_code, 429)

    def test_only_owner_with_csrf_and_valid_revision_can_clear(self):
        url = self.base + 'history/'
        self.room.messages.create(sender='user', text='지우면 안 됨')
        other = Client()
        self.assertEqual(other.delete(url, headers=revision(0)).status_code, 401)
        other.force_login(self.other)
        self.assertEqual(other.delete(url, headers=revision(0)).status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 400)
        self.assertEqual(self.clear(1).status_code, 409)
        self.assertEqual(self.room.messages.count(), 1)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(csrf_client.get(url).status_code, 200)
        self.assertEqual(csrf_client.delete(url, headers=revision(0)).status_code, 403)
        csrf = csrf_client.cookies['csrftoken'].value
        self.assertEqual(csrf_client.delete(url, headers={**revision(0), 'X-CSRFToken': csrf}).status_code, 200)
        self.assertFalse(self.room.messages.exists())


@override_settings(DEBUG=True, LLM_BACKEND='fake', WASSUP_REPLY_DEMO_SECONDS=20, CHANNEL_LAYERS=CHANNELS)
class RoomHistoryRaceTests(Fixtures, TransactionTestCase):
    def test_old_send_waiting_to_enter_transaction_cannot_reinsert_history(self):
        sender = Client()
        sender.force_login(self.owner)
        waiting, resume = Event(), Event()

        def pause(*args, **kwargs):
            waiting.set()
            if not resume.wait(5):
                raise TimeoutError('Timed out waiting for history deletion')
            return accept_message(*args, **kwargs)

        def send():
            try:
                return sender.post(self.base + 'messages/', {'text': '지운 대화'},
                                   headers=revision(0), content_type='application/json')
            finally:
                connections.close_all()

        with patch('chat.views.accept_message', side_effect=pause), ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(send)
            try:
                self.assertTrue(waiting.wait(5))
                self.assertEqual(self.clear().status_code, 200)
            finally:
                resume.set()
            self.assertEqual(pending.result(timeout=5).status_code, 409)
        self.assertFalse(self.room.messages.exists())
        self.assertFalse(MemoryJob.objects.exists())

    def test_clear_during_reply_and_memory_generation_discards_late_output(self):
        source = accept_message(self.room.pk, '오늘 통계 시험이야')
        due = source.reply_plans.get().reply_at

        def clear_during_reply(_context):
            self.assertEqual(self.clear().status_code, 200)
            return {'bubbles': ['지워진 대화의 답장'], 'used_memory_ids': []}

        def reply_during_extraction(*_args):
            with patch('chat.replies.fake_reply', side_effect=clear_during_reply) as reply:
                prepare_next_reply()
                reply.assert_called_once()
            return [{'kind': 'schedule', 'text': '통계 시험', 'event_date': timezone.localdate()}]

        with patch('memory.extraction.extract', side_effect=reply_during_extraction) as extract:
            self.assertTrue(extraction.process_next())
            extract.assert_called_once()
        dispatch_due(due + timedelta(minutes=1))
        self.assertFalse(self.room.messages.exists())
        self.assertFalse(self.room.reply_plans.exists())
        self.assertFalse(Memory.objects.exists())
        self.assertFalse(MemoryJob.objects.exists())
