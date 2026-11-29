import io
import json
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from chat.models import Friendship
from chat.replies import accept_message, dispatch_due, prepare_next_reply
from llm.dialogue import dialogue_input
from llm.models import ProviderCall
from memory.models import RoomMemoryState
from world.models import Character


NOW = datetime(2027, 4, 19, 8, tzinfo=timezone.utc)
PRIVATE = 'private prompt and upstream error'


def unavailable(code=503, headers=None):
    return HTTPError('https://example.invalid/', code, PRIVATE, headers or {}, io.BytesIO(PRIVATE.encode()))


def completed():
    reply = {'bubbles': ['반가워!'], 'used_memory_ids': [], 'attachment': None}
    body = {'status': 'completed', 'output': [
        {'type': 'message', 'content': [{'type': 'output_text', 'text': json.dumps(reply)}]},
    ]}
    return io.BytesIO(json.dumps(body).encode())


@override_settings(LLM_BACKEND='openai', LLM_CHAT_MODEL='primary', LLM_CHAT_EFFORT='low',
                   LLM_CHAT_FALLBACK_MODEL='', LLM_API_KEY='test-key', DEBUG=True, WASSUP_REPLY_DEMO_SECONDS=60)
class ProviderRetryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user('sender')
        character = Character.objects.create(name='도현', age=23)
        cls.room = Friendship.objects.create(user=cls.user, character=character)

    def setUp(self):
        self.clock = self.enterContext(patch('chat.replies.world_now', return_value=NOW))
        self.transport = self.enterContext(patch('llm.dialogue.urlopen'))
        self.plan = accept_message(self.room.pk, PRIVATE).reply_plans.get()

    def prepare(self):
        self.assertTrue(prepare_next_reply())
        self.plan.refresh_from_db()

    def assert_recovered(self, retry_model):
        self.transport.side_effect = [unavailable(), completed()]
        self.prepare()
        self.assertFalse(prepare_next_reply())
        first, second = self.transport.call_args_list
        self.assertEqual(first.kwargs, {'timeout': 12})
        self.assertEqual(second.kwargs, first.kwargs)
        primary, retry = [json.loads(call.args[0].data) for call in (first, second)]
        self.assertEqual(primary.pop('model'), 'primary')
        self.assertEqual(retry.pop('model'), retry_model)
        self.assertFalse(primary['store'])
        self.assertEqual(primary['reasoning'], {'effort': 'low'})
        self.assertEqual(primary, retry)
        calls = ProviderCall.objects.order_by('pk')
        self.assertEqual(list(calls.values_list('purpose', 'model', 'failed', 'cost_usd')), [
            ('chat', 'primary', True, None), ('chat', retry_model, False, None),
        ])
        self.assertEqual((self.plan.model_name, self.plan.result, self.plan.attempts), (retry_model, ['반가워!'], 2))
        self.assertIsNotNone(self.plan.generation_ms)
        dispatch_due(self.plan.reply_at)
        dispatch_due(self.plan.reply_at)
        self.assertEqual(self.plan.bubbles.get().message.text, '반가워!')

    def test_retry_uses_primary_by_default(self):
        self.assert_recovered('primary')

    @override_settings(LLM_CHAT_FALLBACK_MODEL='configured-alternate')
    def test_opt_in_alternate_is_used_and_recorded_only_on_retry(self):
        self.assert_recovered('configured-alternate')

    @override_settings(LLM_CHAT_FALLBACK_MODEL='configured-alternate')
    def test_primary_success_never_uses_alternate(self):
        self.transport.return_value = completed()
        self.prepare()
        self.assertEqual(self.transport.call_count, 1)
        self.assertEqual(json.loads(self.transport.call_args.args[0].data)['model'], 'primary')
        self.assertEqual((self.plan.model_name, self.plan.attempts), ('primary', 1))

    @override_settings(LLM_CHAT_FALLBACK_MODEL='configured-alternate')
    def test_second_failure_stores_local_fallback_once_and_logs_no_private_text(self):
        self.transport.side_effect = [unavailable(502), unavailable()]
        with self.assertLogs('chat.replies', level='INFO') as logs:
            with self.captureOnCommitCallbacks(execute=True):
                self.prepare()
        self.assertNotIn(PRIVATE, ' '.join(logs.output))
        self.assertTrue(any('Reserved dialogue retry' in line and 'HTTP 502' in line for line in logs.output))
        self.assertFalse(prepare_next_reply())
        self.assertEqual((self.transport.call_count, self.plan.attempts, self.plan.model_name), (2, 2, 'fallback'))
        self.assertTrue(self.plan.result)

    def test_ambiguous_errors_invalid_output_and_server_backoff_do_not_retry(self):
        errors = [
            unavailable(400), unavailable(401), unavailable(429), unavailable(500), unavailable(504),
            unavailable(headers={'Retry-After': '5'}), unavailable(headers={'retry-after-ms': '500'}),
            unavailable(headers={'X-Should-Retry': 'False '}), URLError(TimeoutError()), io.BytesIO(b'not JSON'),
        ]
        for index, failure in enumerate(errors, start=1):
            with self.subTest(failure=type(failure), code=getattr(failure, 'code', None)):
                accept_message(self.room.pk, PRIVATE)
                self.transport.reset_mock()
                self.transport.side_effect = [failure]
                self.prepare()
                self.assertEqual(self.transport.call_count, 1)
                self.assertEqual((self.plan.model_name, self.plan.attempts), ('fallback', index))

    def test_retry_requires_time_for_request_before_both_lease_and_reply_deadline(self):
        def late_failure(*args, **kwargs):
            self.clock.return_value = NOW + timedelta(seconds=18)
            raise unavailable()

        for seconds, index in ((25, 1), (60, 2)):
            with self.subTest(scheduled_after=seconds):
                self.clock.return_value = NOW
                accept_message(self.room.pk, PRIVATE)
                self.plan.reply_at = NOW + timedelta(seconds=seconds)
                self.plan.read_at = self.plan.typing_at = NOW
                self.plan.save(update_fields=['reply_at', 'read_at', 'typing_at'])
                self.transport.reset_mock()
                self.transport.side_effect = late_failure
                self.prepare()
                self.assertEqual(self.transport.call_count, 1)
                self.assertEqual((self.plan.model_name, self.plan.attempts), ('fallback', index))

    def test_slow_retry_cannot_replace_a_reply_dispatched_at_the_deadline(self):
        def slow_retry(*args, **kwargs):
            if self.transport.call_count == 1:
                raise unavailable()
            self.clock.return_value = self.plan.reply_at
            dispatch_due(self.plan.reply_at)
            return completed()

        self.transport.side_effect = slow_retry
        self.prepare()
        self.assertEqual((self.transport.call_count, self.plan.attempts, self.plan.model_name), (2, 2, 'fallback'))
        self.assertNotIn('반가워!', self.plan.result)
        message = self.plan.bubbles.get(position=0).message
        self.assertEqual((message.text, message.created_at), (self.plan.result[0], self.plan.reply_at))

    def test_expiry_while_preparing_retry_payload_stops_second_network_request(self):
        # Building the request can include reading image bytes from private storage.
        def build_input(context, photos):
            if self.transport.called:
                self.clock.return_value = NOW + timedelta(seconds=30)
            return dialogue_input(context, photos)

        self.transport.side_effect = [unavailable(), completed()]
        with patch('llm.dialogue.dialogue_input', side_effect=build_input):
            self.prepare()
        self.assertEqual(self.transport.call_count, 1)
        self.assertEqual((self.plan.model_name, self.plan.attempts, self.plan.result), ('', 1, []))
        self.assertIsNone(self.plan.generation_token)

    def fail_after(self, change):
        def provider(*args, **kwargs):
            change()
            raise unavailable()

        self.transport.side_effect = provider
        self.prepare()
        self.assertEqual(self.transport.call_count, 1)
        self.assertEqual((self.plan.result, self.plan.model_name, self.plan.attempts), ([], '', 1))

    def test_changed_preference_stops_retry(self):
        self.fail_after(lambda: get_user_model().objects.filter(pk=self.user.pk).update(preference_revision=1))

    def test_changed_memory_stops_retry(self):
        self.fail_after(lambda: RoomMemoryState.objects.create(room=self.room, revision=1))

    def test_newer_turn_stops_retry(self):
        self.fail_after(lambda: accept_message(self.room.pk, '다른 얘기 할까?'))

    def test_immediate_support_stops_retry(self):
        self.fail_after(lambda: accept_message(self.room.pk, '나 지금 자해할 것 같아'))
        self.assertEqual(self.plan.status, 'discarded')
        self.assertEqual(self.room.messages.filter(support_for__isnull=False).count(), 1)
