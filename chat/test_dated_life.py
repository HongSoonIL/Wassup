from datetime import datetime, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from chat import proactive
from chat.models import Friendship, Message
from chat.replies import accept_message, dispatch_due, prepare_next_reply
from llm.dialogue import context_for, dialogue_input
from memory.models import Memory, RoomMemoryState
from world.clock import KST
from world.daylife import approve_day, ensure_day, save_day
from world.models import Character, State


NOW = datetime(2027, 4, 22, 12, tzinfo=KST)
YESTERDAY = NOW - timedelta(days=1)
DIARY = '텀블러 뚜껑의 고무 패킹을 빼서 따로 말렸어.'


def slot(start, end, activity, state=State.FREE):
    return {'start': start, 'end': end, 'activity': activity, 'state': state}


@override_settings(LLM_BACKEND='fake', DEBUG=False, WASSUP_REPLY_DEMO_SECONDS=0)
class DatedLifeReplies(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.character = Character.objects.create(name='도현', age=23)
        users = get_user_model().objects
        cls.editor = users.create_user('editor')
        cls.first = Friendship.objects.create(user=users.create_user('one'), character=cls.character)
        cls.second = Friendship.objects.create(user=users.create_user('two'), character=cls.character)

    def publish_day(self, instant, day, diary, slots=()):
        record = ensure_day(self.character, day)
        record = save_day(record.pk, record.revision, diary=diary, slots=list(slots), user=self.editor)
        with patch('world.daylife.world_now', return_value=instant):
            return approve_day(record.pk, record.revision, user=self.editor)

    def accept(self, room, text, now=NOW):
        with patch('chat.replies.world_now', return_value=now):
            return accept_message(room.pk, text).reply_plans.get()

    def prepare(self, plan):
        with patch('chat.replies.world_now', return_value=plan.reply_at - timedelta(seconds=1)):
            self.assertTrue(prepare_next_reply())
        plan.refresh_from_db()

    def test_two_accounts_get_the_same_approved_diary_without_a_feed_post(self):
        approved = self.publish_day(YESTERDAY, YESTERDAY.date(), DIARY)
        save_day(approved.pk, approved.revision, diary='수정 중인 일기만 보여야 함', slots=[], user=self.editor)
        self.publish_day(YESTERDAY, NOW.date(), '밤에 택배를 받았어.', [slot('20:00', '21:00', '택배 받기')])
        self.publish_day(YESTERDAY, NOW.date() + timedelta(days=1), '내일 개봉할 소포가 왔어.')
        for room in (self.first, self.second):
            plan = self.accept(room, '어제 뭐 했어?')
            context = context_for(plan, NOW)
            self.assertEqual(context['shared_events'], [])
            self.assertEqual(context['character_diary'], [{'date': YESTERDAY.date().isoformat(), 'diary': DIARY}])
            self.assertIsNone(context['current_activity'])
            prompt = dialogue_input(context, ())
            for hidden in ('수정 중인', '택배', '소포', 'character_day_sources'):
                self.assertNotIn(hidden, prompt)
            self.prepare(plan)
            dispatch_due(plan.reply_at)
            self.assertEqual(room.messages.get(sender=Message.Sender.CHARACTER).text, DIARY)

    def test_draft_never_appears_and_yesterday_is_resolved_at_the_question_date(self):
        hidden = ensure_day(self.character, YESTERDAY.date())
        save_day(hidden.pk, hidden.revision, diary='승인되지 않은 단서', slots=[], user=self.editor)
        self.publish_day(YESTERDAY, NOW.date(), '오늘 저녁 식당에 갔어.')
        plan = self.accept(self.first, '어제 뭐 했어?', now=NOW.replace(hour=23, minute=59))
        self.assertNotIn('character_diary', context_for(plan, NOW + timedelta(days=1)))
        with patch('world.daylife.world_now', return_value=NOW):
            approve_day(hidden.pk, hidden.revision + 1, user=self.editor)
        context = context_for(plan, NOW + timedelta(days=1))
        self.assertEqual(context['character_diary'][0]['diary'], '승인되지 않은 단서')
        self.assertNotIn('식당에 갔어', dialogue_input(context, ()))

    def test_unapproved_edit_preserves_prepared_reply_but_approval_replaces_it(self):
        approved = self.publish_day(YESTERDAY, YESTERDAY.date(), DIARY)
        first = self.accept(self.first, '어제 뭐 했어?')
        self.prepare(first)
        self.assertEqual(first.result, [DIARY])
        revised = save_day(approved.pk, approved.revision, diary='돗자리를 털어서 접었어.', slots=[], user=self.editor)
        dispatch_due(first.reply_at)
        self.assertEqual(self.first.messages.get(sender=Message.Sender.CHARACTER).text, DIARY)

        second = self.accept(self.second, '어제 뭐 했어?')
        self.prepare(second)
        self.assertEqual(second.result, [DIARY])
        with patch('world.daylife.world_now', return_value=second.reply_at - timedelta(milliseconds=20)):
            approve_day(revised.pk, revised.revision, user=self.editor)
        dispatch_due(second.reply_at)
        self.assertEqual(self.second.messages.get(sender=Message.Sender.CHARACTER).text, '돗자리를 털어서 접었어.')

    def test_profile_room_and_list_follow_the_same_approved_schedule(self):
        self.character.routines.create(weekday=NOW.weekday(), start_time=time(11), end_time=time(14),
                                       activity='기본 일과', state=State.FREE)
        self.publish_day(YESTERDAY, NOW.date(), '제빙기를 청소했어.', [slot('12:00', '13:00', '제빙기 청소')])
        self.client.force_login(self.first.user)
        for now, expected in ((NOW, '제빙기 청소'), (NOW + timedelta(hours=1), None)):
            with (
                self.subTest(now=now),
                patch('dashboard.views.world_now', return_value=now),
                patch('chat.views.world_now', return_value=now),
            ):
                status_urls = (
                    '/api/friends/', f'/api/rooms/{self.first.pk}/messages/',
                    f'/api/characters/{self.character.pk}/profile/',
                )
                friends, room, profile = [self.client.get(url).json() for url in status_urls]
                self.assertEqual([friends['friends'][0]['current_activity'], room['current_activity'],
                                  profile['current_activity']], [expected] * 3)

    def test_first_day_approval_replaces_prepared_weekly_activity(self):
        self.character.routines.create(weekday=NOW.weekday(), start_time=time(11), end_time=time(15),
                                       activity='공강', state=State.FREE)
        self.publish_day(YESTERDAY, YESTERDAY.date(), DIARY)
        plan = self.accept(self.first, '너 지금 뭐 해?')
        self.prepare(plan)
        self.assertEqual(plan.result, ['공강 중'])
        self.publish_day(plan.reply_at, NOW.date(), '수리한 자전거를 찾았어.', [
            slot('11:00', '15:00', '자전거 찾는 중'),
        ])
        dispatch_due(plan.reply_at)
        self.assertEqual(self.first.messages.get(sender=Message.Sender.CHARACTER).text, '자전거 찾는 중')

    def test_late_dispatch_uses_new_active_slot_even_in_the_same_edition(self):
        self.publish_day(YESTERDAY, NOW.date(), '점심에는 밥 먹고 오후에는 가방 정리했어.', [
            slot('12:00', '13:00', '점심 먹는 중'),
            slot('13:00', '14:00', '가방 정리 중'),
        ])
        plan = self.accept(self.first, '너 지금 뭐 해?')
        self.prepare(plan)
        self.assertEqual(plan.result, ['점심 먹는 중'])
        dispatch_due(NOW + timedelta(hours=1))
        self.assertEqual(self.first.messages.get(sender=Message.Sender.CHARACTER).text, '가방 정리 중')

    def test_real_reply_timing_uses_two_approved_dates_across_midnight(self):
        sent = NOW.replace(hour=23, minute=56)
        tomorrow = sent.date() + timedelta(days=1)
        self.character.routines.create(weekday=tomorrow.weekday(), start_time=time.min, end_time=time(11),
                                       activity='평소 자는 시간', state=State.SLEEP)
        self.publish_day(NOW, sent.date(), '밤에 일찍 잠들었어.', [slot('22:00', '00:00', '수면', State.SLEEP)])
        self.publish_day(NOW, tomorrow, '아침에 버스를 탔어.', [
            slot('00:00', '06:00', '수면', State.SLEEP),
            slot('06:00', '07:00', '첫차 타고 이동 중', State.MOVING),
        ])
        plan = self.accept(self.first, '너 지금 뭐 해?', now=sent)
        wake = (sent + timedelta(days=1)).replace(hour=6, minute=0)
        self.assertTrue(wake < plan.read_at < plan.reply_at < wake + timedelta(minutes=5))
        context = context_for(plan, plan.reply_at - timedelta(seconds=1))
        self.assertEqual(context['current_activity']['activity'], '첫차 타고 이동 중')
        self.assertTrue(context['woke_before_reply'])
        self.assertNotIn('밤에 일찍 잠들었어', dialogue_input(context, ()))

    def test_proactive_uses_approved_free_slot_and_ignores_a_draft_change(self):
        self.first.proactive_enabled = True
        self.first.save(update_fields=['proactive_enabled'])
        RoomMemoryState.objects.create(room=self.first, enabled=True)
        source = self.first.messages.create(sender=Message.Sender.USER, text='화요일에 통계 시험 있어',
                                            created_at=NOW - timedelta(days=2))
        Memory.objects.create(source=source, kind=Memory.Kind.SCHEDULE, text='통계 시험', event_date=YESTERDAY.date())
        self.character.routines.create(weekday=NOW.weekday(), start_time=time(11), end_time=time(14),
                                       activity='기본 공강', state=State.FREE)
        approval = self.publish_day(YESTERDAY, NOW.date(), '시험 공부했어.', [
            slot('11:00', '14:00', '집중 시간', State.FOCUS),
        ])
        draft = save_day(approval.pk, approval.revision, diary='공강에 잠깐 쉬었어.',
                         slots=[slot('11:00', '14:00', '공강', State.FREE)], user=self.editor)
        with patch('chat.proactive.world_now', return_value=NOW):
            self.assertIsNone(proactive.prepare_next_proactive())
            with patch('world.daylife.world_now', return_value=NOW):
                approve_day(draft.pk, draft.revision, user=self.editor)
            self.assertEqual(proactive.prepare_next_proactive().text, '통계 시험 어땠음?')
