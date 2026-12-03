import re
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, override_settings

from chat import crisis as safety
from chat.models import DailyChatUsage, Message
from chat.replies import dispatch_due, prepare_next_reply
from chat.tests import ChatAPITestBase
from llm.dialogue import context_for
from memory.models import MemoryJob, RoomMemoryState

NOW = datetime(2026, 11, 30, 23, 58, tzinfo=ZoneInfo('Asia/Seoul'))


class SupportLanguageTests(SimpleTestCase):
    def test_disclosure_in_its_own_clause(self):
        for text, reply in (
            ('나 죽고 싶어', safety.CHECK_IN), ('더는 살고 싶지 않아', safety.CHECK_IN),
            ('죽고 싶은 건 아니야. 근데 자해할 것 같아', safety.URGENT),
            ('나 지금 자해했어', safety.URGENT), ('약을 너무 많이 먹었어', safety.URGENT),
            ('친구가 죽고 싶다고 했어', safety.THIRD_PARTY),
            ('드라마 대사였어. 근데 나도 진짜 죽고 싶어', safety.CHECK_IN),
            ('미치겠다 ㅠㅠ 피곤해 죽겠다', None), ('이건 죽고 싶다는 영화 대사야', None),
            ('나 진짜 죽고 싶지는 않아', None), ('죽고 싶은 마음은 없어', None),
            ('자살 예방 교육 가야 돼', None), ('시험 망했다 ㅋㅋ', None),
            ('I want to kill myself', safety.CHECK_IN), ("I'm going to hurt myself", safety.URGENT),
        ):
            with self.subTest(text=text):
                self.assertEqual(safety.response_for(text), reply)

    def test_repeating_follow_ups_name_replies_that_end_them(self):
        hinted = re.findall(r"'([^']+)'", safety.EXIT_HINT)
        self.assertEqual(hinted, ['이제 안전해', '다른 얘기 하자'])
        for previous in (safety.CHECK_IN, safety.URGENT, safety.STAY_CONNECTED, safety.THIRD_PARTY):
            self.assertIn(safety.EXIT_HINT, previous)
            follow_up = safety.response_for('괜찮아졌어', previous)
            self.assertIn(safety.EXIT_HINT, follow_up)
            for text in (*hinted, *(f"'{word}'" for word in hinted), '“이제 안전해.”', "'다른 얘기 하자'!"):
                with self.subTest(previous=previous[:10], text=text):
                    self.assertEqual(safety.response_for(text, follow_up), safety.CLOSE)
        # Habitual reassurance alone still keeps the follow-up open.
        self.assertEqual(safety.response_for('괜찮아', safety.STAY_CONNECTED), safety.STAY_CONNECTED)


@override_settings(LLM_BACKEND='fake', DEBUG=True, WASSUP_REPLY_DEMO_SECONDS=10, CHAT_DAILY_MESSAGE_LIMIT=2)
class ImmediateSupportTests(ChatAPITestBase):
    def setUp(self):
        self.client.force_login(self.jisu)
        RoomMemoryState.objects.create(room=self.room, enabled=True, results_enabled=True)
        self.now = NOW
        self.clock = patch('chat.replies.world_now', side_effect=lambda: self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def send(self, text, *, room=None, **fields):
        return self.post_text((room or self.room).pk, {'text': text, **fields})

    def test_typing_interrupted_and_retry_returns_same_visible_notice(self):
        self.send('오늘 뭐 해?')
        plan = self.room.reply_plans.get()
        dispatch_due(plan.typing_at)
        self.now = plan.typing_at + timedelta(milliseconds=50)
        key = str(uuid4())
        with patch('chat.replies.publish_room_events') as publish:
            with self.captureOnCommitCallbacks(execute=True):
                res = self.send('나 지금 자해할 것 같아', client_message_id=key, source_post_id=999999)
            events = publish.call_args.args[1]
        self.assertEqual(res.status_code, 201)
        receipt = res.json()
        self.assertEqual(receipt['status'], 'read')
        self.assertEqual(receipt['immediate_reply']['text'], safety.URGENT)
        self.assertTrue(receipt['immediate_reply']['safety_notice'])
        self.assertIsNone(receipt['source_post'])
        self.assertEqual([e['type'] for e in events], ['message.read', 'typing.stop', 'message.new'])
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'discarded')
        dispatch_due(plan.reply_at + timedelta(days=1))
        self.assertFalse(prepare_next_reply())
        self.assertEqual(self.send('나 지금 자해할 것 같아', client_message_id=key).json(), receipt)
        visible = self.client.get(self.messages_url(self.room.pk)).json()
        self.assertEqual(visible['messages'][-1], receipt['immediate_reply'])
        self.assertIsNone(visible['typing_until'])
        self.assertEqual(self.room.messages.filter(sender='character').count(), 1)
        self.assertFalse(MemoryJob.objects.filter(message_id=receipt['id']).exists())
        self.assertEqual(DailyChatUsage.objects.get(pk=self.jisu.pk).sent, 1)

    def test_active_support_after_restart_and_privacy_after_return(self):
        self.send('죽고 싶어')
        self.assertEqual(self.send('응').json()['immediate_reply']['text'], safety.URGENT)
        self.assertEqual(self.send('119에 전화했어').json()['immediate_reply']['text'], safety.HELP_COMING)
        self.assertEqual(self.send('지금은 안전해').json()['immediate_reply']['text'], safety.CLOSE)
        self.now += timedelta(seconds=10)
        ordinary = self.send('매점 갈래?').json()
        self.assertEqual(ordinary['status'], 'sent')
        ctx = context_for(self.room.reply_plans.get(), self.now)
        self.assertEqual([turn['text'] for turn in ctx['recent_turns']], ['매점 갈래?'])
        self.assertEqual(MemoryJob.objects.count(), 1)

    def test_expired_window_returns_to_schedule(self):
        self.send('죽고 싶어')
        self.now += safety.FOLLOWUP_WINDOW + timedelta(seconds=1)
        self.assertEqual(self.send('배고프다').json()['status'], 'sent')

    def test_late_generation_and_pending_bubbles_cannot_overwrite_support(self):
        self.send('안녕')
        plan = self.room.reply_plans.get()
        with patch('chat.replies.fake_reply', side_effect=lambda ctx: self.late_reply()):
            prepare_next_reply()
        dispatch_due(plan.reply_at)
        self.assertEqual(list(self.room.messages.filter(sender='character').values_list('text', flat=True)), [safety.CHECK_IN])

    def test_remaining_bubbles_are_cancelled_even_in_a_typing_interval(self):
        self.send('안녕')
        plan = self.room.reply_plans.get()
        with patch('chat.replies.fake_reply', return_value={'bubbles': ['첫 말', '원래 다음 말'], 'used_memory_ids': []}):
            prepare_next_reply()
        dispatch_due(plan.reply_at)
        second = plan.bubbles.get(position=1)
        dispatch_due(second.typing_at)
        self.now = second.typing_at + timedelta(milliseconds=10)
        self.send('자해하고 싶어')
        dispatch_due(plan.reply_at + timedelta(hours=3))
        second.refresh_from_db()
        self.assertEqual(second.status, 'cancelled')
        self.assertEqual(list(self.room.messages.filter(sender='character').values_list('text', flat=True)), ['첫 말', safety.CHECK_IN])

    def late_reply(self):
        self.send('죽고 싶어')
        return {'bubbles':['이미 늦은 답장'], 'used_memory_ids':[]}

    def test_limit_counts_all_rooms_once_and_rolls_over_in_seoul(self):
        second = self.jisu.friendships.create(character=self.seoyun)
        key = str(uuid4())
        self.send('첫째', client_message_id=key)
        self.send('재시도', client_message_id=key)
        self.send('둘째', room=second)
        limit = self.send('셋째', room=second)
        self.assertEqual(limit.status_code, 429)
        self.assertEqual(limit['Retry-After'], '120')
        self.assertFalse(Message.objects.filter(text='셋째').exists())
        self.assertTrue(self.send('죽고 싶어', room=second).json()['immediate_reply']['safety_notice'])
        second.delete()
        self.assertEqual(self.send('셋째').status_code, 429)
        self.now += timedelta(minutes=2)
        self.assertEqual(self.send('다음날').status_code, 201)
        self.assertEqual(DailyChatUsage.objects.get(pk=self.jisu.pk).sent, 1)
