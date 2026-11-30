from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from chat.models import DailyChatUsage, Friendship, Message, ReplyBubble, ReplyPlan
from llm.models import ProviderCall
from world.models import Character, FeedPost, PublicationWeek
from world.publication_models import PhotoJob

from .readiness import weekly_chat_accounts


NOW = datetime(2027, 4, 19, 9, tzinfo=ZoneInfo('Asia/Seoul'))
MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
TICK = timedelta(microseconds=1)


class ReadinessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = get_user_model().objects.create_user('private-operator-identity')
        permission = Permission.objects.get(content_type__app_label='world', codename='publish_week')
        cls.operator.user_permissions.add(permission)
        cls.character = Character.objects.create(name='서윤', age=22, major='디자인')

    def setUp(self):
        self.url = reverse('studio-readiness')
        self.enterContext(patch('dashboard.readiness.world_now', return_value=NOW))

    def snapshot(self):
        self.client.force_login(self.operator)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertFalse(any(q['sql'].startswith(('UPDATE ', 'INSERT ', 'DELETE ')) for q in queries))
        private_values = ('private-operator-identity', 'private-account-name', 'private-message-body', 'private-error-detail')
        for private in private_values:
            self.assertNotContains(response, private)
        return response

    def test_studio_link_and_readiness_use_publish_permission(self):
        self.assertRedirects(self.client.get(self.url), '/login/?next=' + self.url)
        staff = get_user_model().objects.create_user('staff', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get('/studio/').status_code, 403)
        self.assertNotContains(self.client.get('/feed/'), self.url)

        self.client.force_login(self.operator)
        self.assertContains(self.client.get('/studio/?week_start=2027-04-19'),
                            f'href="{self.url}?week_start=2027-04-19">운영 현황</a>')
        self.assertNotContains(self.client.get('/feed/'), self.url)
        self.assertEqual(self.client.post(self.url).status_code, 405)
        response = self.snapshot()
        self.assertContains(response, '집계 대상 없음', count=2)
        context = response.context
        self.assertEqual(context['delivered'], {'total': 0, 'late': 0, 'fallback': 0})
        self.assertEqual(context['activation'], {'signups': 0, 'chatted': 0})
        self.assertEqual(context['weekly_chat_accounts'], 0)
        self.assertEqual(context['participation'], [
            {'days': days, 'signups': 0, 'chatted': 0, 'percent': None} for days in (1, 7)
        ])
        self.assertContains(response, '계측 도입 후 기록된 모델 호출이 아직 없습니다.')
        self.assertIsNone(context['model_usage']['first_observed_at'])

    def test_model_usage_groups_observed_calls_by_model_purpose_and_time_window(self):
        midnight = NOW.replace(hour=0)

        def call(at, purpose='chat', model='synthetic-model', **fields):
            defaults = {'failed': False, 'elapsed_ms': 15, **fields}
            return ProviderCall.objects.create(started_at=at, purpose=purpose, model=model, **defaults)

        first = call(NOW - DAY - TICK)
        call(NOW - DAY, cost_usd=Decimal('0.001'), input_tokens=2, elapsed_ms=10)
        call(midnight - TICK, failed=True, output_tokens=3, elapsed_ms=20)
        call(midnight, cost_usd=Decimal('0'), total_tokens=0, elapsed_ms=30)
        call(NOW, purpose='memory', input_tokens=4)
        call(NOW, model='alternate-model', failed=True)
        call(NOW + TICK, model='future-model')

        response = self.snapshot()
        usage = response.context['model_usage']
        self.assertEqual(usage['first_observed_at'], first.started_at)
        self.assertEqual(usage['today_kst']['since'], midnight)
        last_24h = usage['last_24h']['models']
        self.assertEqual([(r['model'], r['purpose'], r['calls']) for r in last_24h], [
            ('alternate-model', 'chat', 1), ('synthetic-model', 'chat', 3), ('synthetic-model', 'memory', 1),
        ])
        chat = last_24h[1]
        self.assertEqual((chat['failed'], chat['avg_ms'], chat['reported_costs'], chat['cost_usd']),
                         (1, 20, 2, Decimal('0.001')))
        self.assertEqual((chat['input_tokens'], chat['output_tokens'], chat['total_tokens']), (2, 3, 0))
        today_chat = usage['today_kst']['models'][1]
        self.assertEqual((today_chat['calls'], today_chat['failed'], today_chat['cost_usd']), (1, 0, Decimal('0')))
        self.assertIsNone(last_24h[2]['cost_usd'])
        self.assertContains(response, '(2/3건)')
        self.assertContains(response, '미보고')
        self.assertNotContains(response, 'future-model')

    def test_monitor_api_uses_operator_permission_and_json_null_for_missing_cost(self):
        url = reverse('admin-monitor')
        self.assertEqual(self.client.get(url).status_code, 401)
        staff = get_user_model().objects.create_user('staff-only', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.operator)
        self.assertEqual(self.client.post(url).status_code, 405)
        ProviderCall.objects.create(started_at=NOW, purpose='image', model='image-model', failed=False, elapsed_ms=150)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        row = response.json()['model_usage']['today_kst']['models'][0]
        self.assertEqual((row['purpose'], row['calls'], row['reported_costs'], row['cost_usd']), ('image', 1, 0, None))

    def test_admin_shortcuts_follow_staff_and_actual_model_permissions(self):
        def grant(*names):
            perms = Permission.objects.filter(content_type__app_label='world', codename__in=names)
            self.operator.user_permissions.add(*perms)

        def shortcuts(expected):
            for page in ('/studio/', self.url):
                response = self.client.get(page)
                urls = [link['url'] for link in response.context['character_admin_links']]
                self.assertCountEqual(urls, expected)
                for url in expected:
                    self.assertContains(response, url)

        self.client.force_login(self.operator)
        grant('view_persona')
        shortcuts([])  # Even a model permission requires staff status to enter the admin site.
        self.operator.is_staff = True
        self.operator.save(update_fields=['is_staff'])
        persona = reverse('admin:world_persona_changelist')
        character = reverse('admin:world_character_changelist')
        routine_add = reverse('admin:world_routinetemplate_add')
        shortcuts([persona])
        self.assertEqual(self.client.get(persona).status_code, 200)
        self.assertEqual(self.client.get(character).status_code, 403)
        grant('change_character', 'add_routinetemplate')
        shortcuts([persona, character, routine_add])
        self.assertEqual(self.client.get(character).status_code, 200)
        self.assertEqual(self.client.get(routine_add).status_code, 200)
        self.assertNotContains(self.client.get('/feed/'), 'studio-admin-links')

    def test_reply_backlog_and_actual_first_bubble_outcomes(self):
        room = Friendship.objects.create(user=self.operator, character=self.character)
        trigger = Message.objects.create(room=room, sender='user', text='private-message-body')

        def plan(status, due, model=''):
            return ReplyPlan.objects.create(
                room=room, trigger_message=trigger, status=status, model_name=model,
                read_at=due, typing_at=due, reply_at=due,
            )

        def deliver(plan, instant, position=0):
            message = Message.objects.create(
                room=room, sender='character', text='private-message-body', created_at=instant,
            )
            ReplyBubble.objects.create(
                plan=plan, position=position, status='sent', text=message.text, message=message,
            )

        for status in ('planned', 'read', 'ready', 'generating'):
            plan(status, NOW - DAY * 2)
        for status in ('failed', 'discarded', 'sending', 'sent'):
            plan(status, NOW - DAY * 2)
        plan('read', NOW - MINUTE)
        plan('ready', NOW + MINUTE)
        # A cancelled follow-up does not erase the actual first delivery or count as another reply.
        cancelled = plan('discarded', NOW - DAY - MINUTE - TICK, 'fallback')
        deliver(cancelled, NOW - DAY)
        sending = plan('sending', NOW - MINUTE, 'sample')
        deliver(sending, NOW)
        deliver(sending, NOW, position=1)
        deliver(plan('sent', NOW - DAY * 2, 'fallback'), NOW - DAY - TICK)
        deliver(plan('sent', NOW - DAY, 'fallback'), NOW + TICK)
        plan('sent', NOW - DAY, 'fallback')  # Legacy plan without an actual first bubble timestamp.
        response = self.snapshot()
        self.assertEqual(response.context['replies'], {'overdue': 4, 'failed': 1})
        self.assertEqual(response.context['delivered'], {'total': 2, 'late': 1, 'fallback': 1})
        self.assertContains(response, '<div><dt>첫 답장 지연</dt><dd>4<small>건</small></dd></div>', html=True)
        self.assertContains(response, '<div><dt>그중 대체 문구로 발송</dt><dd>1건</dd></div>', html=True)

    def test_publication_states_and_photo_start_window(self):
        failed = PublicationWeek.objects.create(
            start=NOW.date(), generation='failed', generation_error='private-error-detail',
        )
        PublicationWeek.objects.create(start=NOW.date() + 7 * DAY, generation='pending')
        for state, due in (
            ('scheduled', NOW - DAY * 10), ('scheduled', NOW - MINUTE), ('scheduled', NOW + DAY),
            ('failed', NOW - DAY), ('draft', NOW - DAY), ('published', NOW - DAY), ('skipped', NOW - DAY),
        ):
            FeedPost.objects.create(
                week=failed, character=self.character, state=state, publish_at=due, last_error='private-error-detail',
            )
        post = failed.posts.get(state='draft')
        for state, started in (
            ('failed', NOW - DAY), ('failed', NOW - DAY - TICK), ('failed', NOW + TICK), ('ready', NOW),
        ):
            PhotoJob.objects.create(
                post=post, version=1, scene={}, state=state, started_at=started, detail='private-error-detail',
            )
        context = self.snapshot().context
        self.assertEqual(context['publications'], {'overdue': 1, 'failed': 1})
        self.assertEqual(context['failed_weeks'], 1)
        self.assertEqual(context['failed_photos'], 1)

    def test_signup_cohort_counts_distinct_accounts_with_retained_user_messages(self):
        def account(name, consent):
            user = get_user_model().objects.create_user(name, agreed_at=consent)
            return Friendship.objects.create(user=user, character=self.character)

        first = account('private-account-name', NOW - 7 * DAY)
        for instant in (NOW - 7 * DAY, NOW):
            Message.objects.create(room=first, sender='user', kind='photo', created_at=instant)
        silent = account('silent', NOW - DAY)
        Message.objects.create(room=silent, sender='character', created_at=NOW)
        Message.objects.create(room=silent, sender='user', created_at=NOW - DAY - TICK)
        Message.objects.create(room=silent, sender='user', created_at=NOW + TICK)
        deleted = account('deleted-room', NOW)
        Message.objects.create(room=deleted, sender='user', created_at=NOW)
        deleted.delete()
        for name, consent in (('early', NOW - 7 * DAY - TICK), ('future', NOW + TICK), ('provisioned', None)):
            Message.objects.create(room=account(name, consent), sender='user', created_at=NOW)
        response = self.snapshot()
        self.assertEqual(response.context['activation'], {'signups': 3, 'chatted': 1})
        self.assertContains(response, '0 / 2명 (0%)')
        self.assertContains(response, '집계 대상 없음', count=1)

    def test_participation_counts_exact_completed_kst_days_per_account(self):
        midnight = NOW.replace(hour=0)

        def signup(name, consent):
            user = get_user_model().objects.create_user(name, agreed_at=consent)
            return Friendship.objects.create(user=user, character=self.character)

        def chat(room, at, **kwargs):
            return Message.objects.create(room=room, created_at=at, sender=kwargs.pop('sender', 'user'), **kwargs)

        # A few microseconds across KST midnight qualify as the next calendar day.
        early = signup('early-chat', midnight - 7 * DAY - TICK)
        chat(early, midnight - 7 * DAY)
        chat(early, midnight - TICK, kind='photo')
        second_room = Friendship.objects.create(user=early.user, character=Character.objects.create(name='도현', age=23))
        chat(second_room, midnight - TICK)
        absent = signup('no-surviving-chat', midnight - 8 * DAY)
        chat(absent, midnight - DAY, sender='character')
        chat(absent, midnight - DAY).delete()
        chat(absent, midnight)  # D+8
        mature_for_one = signup('one-only', midnight - DAY - TICK)
        chat(mature_for_one, midnight - DAY)
        partial_seven = signup('still-day-seven', midnight - 7 * DAY)
        chat(partial_seven, midnight)
        chat(signup('still-day-one', midnight - DAY), midnight)
        chat(signup('no-consent', None), midnight - DAY)

        response = self.snapshot()
        self.assertEqual(response.context['participation'], [
            {'days': 1, 'signups': 4, 'chatted': 2, 'percent': 50},
            {'days': 7, 'signups': 2, 'chatted': 1, 'percent': 50},
        ])
        self.assertContains(response, '2 / 4명 (50%)')
        self.assertContains(response, '1 / 2명 (50%)')

    def test_weekly_chat_counts_accounts_across_rooms_and_kst_dates(self):
        midnight = NOW.replace(hour=0)
        start = midnight - 6 * DAY
        second_character = Character.objects.create(name='도현', age=23)

        def room(name, **flags):
            user = get_user_model().objects.create_user(name, **flags)
            return Friendship.objects.create(user=user, character=self.character)

        def send(room, at, sender='user', **fields):
            return room.messages.create(created_at=at.astimezone(UTC), sender=sender, **fields)

        returning = room('private-account-name')
        second_room = Friendship.objects.create(user=returning.user, character=second_character)
        send(returning, start, text='private-message-body')
        send(second_room, midnight - TICK, kind='photo')
        send(returning, midnight)
        send(second_room, midnight + TICK)

        frequent = room('frequent')
        for day in range(7):
            send(frequent, start + day * DAY)

        # Every other account has at most two qualifying dates, even with these extra rows.
        boundary = room('outside-window')
        for at in (start - TICK, start + DAY, NOW - DAY, NOW + TICK):
            send(boundary, at)

        quiet = room('quiet')
        send(quiet, start)
        send(quiet, start + TICK)
        send(quiet, start + DAY)
        quiet_second = Friendship.objects.create(user=quiet.user, character=second_character)
        for at in (midnight - 2 * DAY, midnight - DAY, midnight):
            send(quiet, at, sender='character')
            ProviderCall.objects.create(started_at=at, purpose='chat', model='synthetic-model', failed=False, elapsed_ms=1)
        DailyChatUsage.objects.create(user=quiet.user, day=NOW.date(), sent=3)
        send(quiet_second, midnight - DAY).delete()
        send(quiet_second, midnight)
        quiet_second.delete()

        for flags in ({'is_staff': True}, {'is_superuser': True}):
            employee = room(next(iter(flags)), **flags)
            for at in (start, midnight - TICK, NOW):
                send(employee, at)

        with self.assertNumQueries(1):
            self.assertEqual(weekly_chat_accounts(NOW.astimezone(UTC)), 2)
        response = self.snapshot()
        self.assertEqual(response.context['weekly_chat_accounts'], 2)
        self.assertContains(response, '<div><dt>해당 계정 수</dt><dd>2개</dd></div>', html=True)
        monitor = self.client.get(reverse('admin-monitor'))
        self.assertEqual(monitor.json()['weekly_chat_accounts'], 2)
        self.assertNotContains(monitor, returning.user.username)
        self.assertNotContains(monitor, 'private-message-body')
        send(boundary, NOW)
        self.assertEqual(weekly_chat_accounts(NOW), 3)

    def test_weekly_chat_rolls_at_seoul_midnight(self):
        midnight = NOW.replace(hour=0)
        room = Friendship.objects.create(user=self.operator, character=self.character)
        for at in (midnight - 7 * DAY, midnight - 2 * DAY, midnight - TICK):
            room.messages.create(sender='user', created_at=at)

        self.assertEqual(weekly_chat_accounts((midnight - TICK).astimezone(UTC)), 1)
        self.assertEqual(weekly_chat_accounts(midnight.astimezone(UTC)), 0)
