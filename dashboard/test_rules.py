import io
import json
from datetime import datetime, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from chat.models import Friendship
from chat.replies import accept_message, prepare_next_reply
from llm.dialogue import INSTRUCTIONS, OPERATOR_TONE_INSTRUCTIONS, openai_reply
from world.models import Character

from .rules_models import DialogueRules, TONE_GUIDANCE_LIMIT


GUIDANCE = '기쁜 소식에는 짧고 다정한 문장으로 답해.'


def completed_reply(*, include_attachment=False):
    reply = {'bubbles': ['반가워!'], 'used_memory_ids': []}
    if include_attachment:
        reply['attachment'] = None
    return io.BytesIO(json.dumps({'status': 'completed', 'output': [
        {'type': 'message', 'content': [{'type': 'output_text', 'text': json.dumps(reply)}]},
    ]}).encode())


class StandalonePromptTests(SimpleTestCase):
    def test_standalone_prompt_uses_defaults_without_a_database(self):
        context = {'character': {'bubble_range': [1, 2]}, 'authorized_memories': []}
        with patch('llm.dialogue.urlopen', return_value=completed_reply()) as provider:
            self.assertEqual(openai_reply(context), {'bubbles': ['반가워!'], 'used_memory_ids': []})
        payload = json.loads(provider.call_args.args[0].data)
        self.assertEqual(json.loads(payload['input']), context)
        self.assertTrue(payload['instructions'].startswith(INSTRUCTIONS))
        self.assertNotIn(OPERATOR_TONE_INSTRUCTIONS, payload['instructions'])


class RulesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.member = users.create_user('member', is_staff=True)
        cls.publisher = users.create_user('publisher')
        cls.editor = users.create_user('editor')
        cls.publisher.user_permissions.add(
            Permission.objects.get(content_type__app_label='world', codename='publish_week'),
        )
        cls.editor.user_permissions.add(
            Permission.objects.get(content_type__app_label='dashboard', codename='change_dialoguerules'),
        )

    def setUp(self):
        self.api = reverse('admin-rules')
        self.page = reverse('studio-rules')

    def save(self, revision, guidance):
        return self.client.put(self.api, {'revision': revision, 'tone_guidance': guidance},
                               content_type='application/json')

    def test_review_and_edit_permissions(self):
        self.assertEqual(self.client.get(self.api).status_code, 401)
        self.assertRedirects(self.client.get(self.page), '/login/?next=' + self.page)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.api).status_code, 403)
        self.assertEqual(self.save(0, GUIDANCE).status_code, 403)
        self.assertEqual(self.client.get(self.page).status_code, 403)
        self.assertNotContains(self.client.get('/feed/'), self.page)

        self.client.force_login(self.publisher)
        response = self.client.get(self.api)
        self.assertFalse(response.json()['can_edit'])
        self.assertEqual(response.json()['fixed_rules'][0]['text'], INSTRUCTIONS)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(self.save(0, GUIDANCE).status_code, 403)
        denied = self.client.post(self.page, {'revision': 0, 'action': 'reset'})
        self.assertContains(denied, '바꾸려면 변경 권한이 필요해요.', status_code=403)
        self.assertIn('text/html', denied['Content-Type'])
        self.assertContains(self.client.get('/studio/?week_start=2027-04-19'),
                            f'href="{self.page}?week_start=2027-04-19">대화 규칙</a>')
        page = self.client.get(self.page)
        self.assertContains(page, 'AI냐고 물으면 솔직히 그렇다고 답한다.')
        self.assertNotContains(page, '<textarea')
        self.assertNotContains(page, '기본값으로 되돌리기')
        self.assertFalse(DialogueRules.objects.exists())

    def test_rules_only_navigation_and_studio_brand_stay_on_permitted_route(self):
        self.client.force_login(self.editor)
        page = self.client.get(self.page)
        self.assertContains(page, f'class="studio-brand" href="{self.page}"')
        self.assertContains(page, f'href="{self.page}" aria-current="page">대화 규칙</a>')
        self.assertContains(page, '<textarea')
        # The studio script counts code points; native maxlength would count an emoji as two.
        self.assertContains(page, 'name="tone_guidance" data-max-chars="1200"')
        self.assertContains(page, 'dashboard/text-limit.js')
        for name in ('studio', 'studio-days', 'studio-readiness'):
            with self.subTest(name=name):
                self.assertNotContains(page, f'href="{reverse(name)}"')
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)

    def test_put_requires_csrf_and_returns_current_state_for_stale_updates(self):
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.editor)
        self.assertEqual(self.save(0, GUIDANCE).status_code, 403)
        response = self.client.get(self.api)
        self.assertTrue(response.json()['can_edit'])
        token = self.client.cookies['csrftoken'].value

        def update(revision, guidance):
            return self.client.put(self.api, {'revision': revision, 'tone_guidance': guidance},
                                   content_type='application/json', headers={'X-CSRFToken': token})

        self.assertEqual(update(9, GUIDANCE).status_code, 409)
        self.assertFalse(DialogueRules.objects.exists())
        self.assertEqual(update(0, GUIDANCE).json()['revision'], 1)
        stale = update(0, '')
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()['code'], 'rules_changed')
        self.assertEqual(stale.json()['current'], {'revision': 1, 'tone_guidance': GUIDANCE})
        self.assertEqual(self.client.get(self.api).json()['tone_guidance'], GUIDANCE)
        self.assertEqual(update(1, '').json()['revision'], 2)
        self.assertEqual(DialogueRules.current().tone_guidance, '')
        self.assertEqual(DialogueRules.objects.count(), 1)

    def test_put_rejects_noneditable_fields_and_invalid_input(self):
        self.client.force_login(self.editor)
        for revision, text in ((True, ''), (-1, ''), (0, '가' * (TONE_GUIDANCE_LIMIT + 1)), (0, '\x00'), (0, '\ud800')):
            with self.subTest(revision=revision, guidance=repr(text)[:30]):
                self.assertEqual(self.save(revision, text).status_code, 400)
        update = {'revision': 0, 'tone_guidance': GUIDANCE, 'fixed_rules': []}
        self.assertEqual(self.client.put(self.api, update, content_type='application/json').status_code, 400)
        self.assertFalse(DialogueRules.objects.exists())

    def test_form_line_breaks_count_as_one_character(self):
        self.client.force_login(self.editor)
        guidance = '\n'.join(['가' * 599, '나' * (TONE_GUIDANCE_LIMIT - 600)])
        # Browsers send a line break in a form field as CRLF.
        data = {'revision': 0, 'tone_guidance': guidance.replace('\n', '\r\n'), 'action': 'save'}
        self.assertRedirects(self.client.post(self.page, data), self.page + '?result=saved')
        self.assertEqual(DialogueRules.current().tone_guidance, guidance)
        data = {'revision': 1, 'tone_guidance': data['tone_guidance'] + '다', 'action': 'save'}
        self.assertEqual(self.client.post(self.page, data).status_code, 400)

    def test_editor_page_saves_reviews_conflicts_and_resets(self):
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.editor)
        page = self.client.get(self.page)
        self.assertContains(page, '새 채팅 답장 생성부터')
        token = self.client.cookies['csrftoken'].value
        data = {'revision': 0, 'tone_guidance': GUIDANCE, 'action': 'save'}
        self.assertEqual(self.client.post(self.page, data).status_code, 403)

        def submit(**changes):
            return self.client.post(self.page, {**data, **changes, 'csrfmiddlewaretoken': token})

        self.assertRedirects(submit(), self.page + '?result=saved')
        self.assertContains(self.client.get(self.page), GUIDANCE)
        stale = submit(tone_guidance='편집 중인 초안')
        self.assertContains(stale, '현재 적용 중인 지침', status_code=409)
        self.assertContains(stale, GUIDANCE, status_code=409)
        self.assertContains(stale, '편집 중인 초안', status_code=409)
        self.assertContains(stale, 'name="revision" value="1"', status_code=409)
        self.assertRedirects(submit(revision=1, action='reset'), self.page + '?result=reset')
        page = self.client.get(self.page + '?result=reset')
        self.assertContains(page, '기본 대화 규칙으로 되돌렸어요.')
        self.assertNotContains(page, GUIDANCE)

    @override_settings(LLM_BACKEND='openai', LLM_API_KEY='test', DEBUG=True, WASSUP_REPLY_DEMO_SECONDS=60)
    def test_new_chat_generation_uses_subordinate_guidance_until_reset(self):
        character = Character.objects.create(name='서윤', age=22)
        first_room = Friendship.objects.create(user=self.member, character=character)
        next_room = Friendship.objects.create(user=self.publisher, character=character)
        now = datetime(2027, 4, 19, 8, tzinfo=timezone.utc)
        self.client.force_login(self.editor)
        self.assertEqual(self.save(0, GUIDANCE).status_code, 200)

        with patch('chat.replies.world_now', return_value=now), patch('llm.dialogue.urlopen') as provider:
            provider.side_effect = lambda *args, **kwargs: completed_reply(include_attachment=True)
            first_plan = accept_message(first_room.pk, '좋은 소식 있어').reply_plans.get()
            self.assertTrue(prepare_next_reply())
            first_payload = json.loads(provider.call_args.args[0].data)
            self.assertEqual(json.loads(first_payload['input'])['operator_tone_guidance'], GUIDANCE)
            self.assertTrue(first_payload['instructions'].startswith(INSTRUCTIONS))
            self.assertTrue(first_payload['instructions'].endswith(OPERATOR_TONE_INSTRUCTIONS))
            self.assertNotIn(GUIDANCE, first_payload['instructions'])

            self.assertEqual(self.save(1, '').status_code, 200)
            accept_message(next_room.pk, '요즘 어때?')
            self.assertTrue(prepare_next_reply())
            next_payload = json.loads(provider.call_args.args[0].data)
            self.assertNotIn('operator_tone_guidance', json.loads(next_payload['input']))
            self.assertTrue(next_payload['instructions'].startswith(INSTRUCTIONS))
            self.assertNotIn(OPERATOR_TONE_INSTRUCTIONS, next_payload['instructions'])
        first_plan.refresh_from_db()
        self.assertEqual(first_plan.result, ['반가워!'])
