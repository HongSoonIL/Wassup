from datetime import datetime, timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts.models import PersonalPost, User
from chat.models import Friendship, Message
from chat.proactive import prepare_next_proactive
from memory.models import Memory, RoomMemoryState
from world.clock import KST
from world.daylife import approve_day
from world.models import Character, CharacterDay, State


@override_settings(LLM_BACKEND='fake', CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class WeekendOutreachTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_world', stdout=StringIO())

    def candidates(self, now):
        # Each scenario has its own account so the daily limit and birthday priority still apply.
        expected = {}
        for friend in Character.objects.filter(name__in=['도현', '서윤']):
            for kind in ('schedule', 'post', 'birthday'):
                user = User.objects.create_user(f'{kind}-{friend.pk}', birthday_month=now.month,
                                                birthday_day=now.day, birthday_shared=(kind == 'birthday'))
                room = Friendship.objects.create(user=user, character=friend, proactive_enabled=True)
                if kind == 'schedule':
                    RoomMemoryState.objects.create(room=room, enabled=True)
                    source = room.messages.create(sender='user', text='내일 국어 시험 있어',
                                                  created_at=now - timedelta(days=2))
                    Memory.objects.create(source=source, kind='schedule', text='국어 시험',
                                          event_date=now.date() - timedelta(days=1))
                elif kind == 'post':
                    with patch('django.utils.timezone.now', return_value=now - timedelta(hours=2)):
                        PersonalPost.objects.create(owner=user, caption='라떼를 마시며 포스터 디자인을 끝냈어')
                expected[room.pk] = {'schedule': '국어 시험', 'post': '얘기', 'birthday': '생일 축하'}[kind]
        self.assertEqual(len(expected), 6)
        return expected

    def check_deliveries(self, now):
        expected = self.candidates(now)
        with patch('django.utils.timezone.now', return_value=now.replace(minute=0) - timedelta(minutes=1)):
            self.assertIsNone(prepare_next_proactive())  # A gap before the free slot isn't a free slot.
        with patch('django.utils.timezone.now', return_value=now):
            for _ in range(len(expected)):
                msg = prepare_next_proactive()
                self.assertIsNotNone(msg)
                self.assertIn(msg.room_id, expected)
                self.assertIn(expected.pop(msg.room_id), msg.text)
            self.assertIsNone(prepare_next_proactive())  # Another worker tick must not send duplicates.
        self.assertEqual(Message.objects.filter(sender='character').count(), 6)

    def test_default_saturday_lunch(self):
        self.check_deliveries(datetime(2026, 12, 19, 12, 45, tzinfo=KST))

    def test_default_sunday_evening(self):
        self.check_deliveries(datetime(2026, 12, 20, 18, 45, tzinfo=KST))

    def test_approved_busy_slot_and_approved_gap_override_weekend_defaults(self):
        now = datetime(2026, 12, 19, 12, 45, tzinfo=KST)
        self.candidates(now)
        editor = User.objects.create_user('editor')
        with patch('django.utils.timezone.now', return_value=now):
            for friend in Character.objects.all():
                slots = ([{'start': '12:00', 'end': '14:00', 'activity': '알바', 'state': State.FOCUS}]
                         if friend.name == '도현' else [])
                day = CharacterDay.objects.create(character=friend, day=now.date(),
                                                  draft={'diary': '오늘 일과', 'slots': slots})
                approve_day(day.pk, day.revision, user=editor)
            self.assertIsNone(prepare_next_proactive())
            self.assertFalse(Message.objects.filter(sender='character').exists())
