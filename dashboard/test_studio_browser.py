"""Run after pnpm build with WASSUP_BROWSER_TESTS=1, Python Playwright and its Chromium installed."""

import os
from datetime import UTC, date, datetime, time
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse

from world.models import Character, CharacterDay, RoutineTemplate, State

from .rules_models import DialogueRules


@skipUnless(os.environ.get('WASSUP_BROWSER_TESTS') == '1', 'Opt-in production frontend test')
@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class StudioTextLimitBrowserTests(StaticLiveServerTestCase):
    day = date(2027, 4, 20)

    def fill_to_limit(self, page, box, limit):
        """Emoji count as one character, and typing in the middle of a full field keeps its end."""
        from playwright.sync_api import expect

        text = '🙂' * (limit - 2) + '가끝'
        box.fill('')
        box.focus()
        page.keyboard.insert_text(text + '초과')
        expect(box).to_have_value(text)
        box.evaluate('(el) => el.setSelectionRange(2, 2)')
        page.keyboard.insert_text('추가')
        expect(box).to_have_value(text)
        return text

    def test_day_and_rule_fields_take_as_many_emoji_as_the_server_saves(self):
        from playwright.sync_api import sync_playwright

        operator = get_user_model().objects.create_user('studio-browser')
        operator.user_permissions.add(
            Permission.objects.get(content_type__app_label='world', codename='publish_week'),
            Permission.objects.get(content_type__app_label='dashboard', codename='change_dialoguerules'),
        )
        character = Character.objects.create(name='수민', age=22, major='디자인')
        RoutineTemplate.objects.create(character=character, weekday=self.day.weekday(), start_time=time(18),
                                       end_time=time(0), activity='작업실에서 인쇄', state=State.FOCUS)
        self.enterContext(patch('dashboard.day_views.world_now', return_value=datetime(2027, 4, 19, 16, tzinfo=UTC)))
        selected = reverse('studio-days', query={'character': character.pk, 'date': self.day.isoformat()})
        self.client.force_login(operator)
        self.client.post(selected, {'action': 'create'})

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            cookie = settings.SESSION_COOKIE_NAME
            page.context.add_cookies([{'name': cookie, 'value': self.client.cookies[cookie].value,
                                       'url': self.live_server_url}])
            page.goto(self.live_server_url + selected)
            diary = self.fill_to_limit(page, page.locator('#day-diary'), 4_000)
            activity = page.locator('input[name="slot_activity"]').first
            activity_text = self.fill_to_limit(page, activity, 100)
            page.get_by_role('button', name='일과 추가').click()
            self.fill_to_limit(page, page.locator('input[name="slot_activity"]').last, 100)
            page.locator('button[name="remove_slot"]').last.click()
            with page.expect_response(lambda response: response.request.method == 'POST') as saved:
                page.locator('button.accent[value="save"]').click()
            self.assertLess(saved.value.status, 400, page.locator('main').inner_text()[:300])

            page.goto(self.live_server_url + reverse('studio-rules'))
            tone = self.fill_to_limit(page, page.locator('#tone-guidance'), 1_200)
            with page.expect_response(lambda response: response.request.method == 'POST') as saved:
                page.get_by_role('button', name='지침 저장').click()
            self.assertLess(saved.value.status, 400)
            browser.close()

        record = CharacterDay.objects.get(character=character, day=self.day)
        self.assertEqual(record.draft['diary'], diary)
        self.assertEqual(record.draft['slots'][0]['activity'], activity_text)
        self.assertEqual(DialogueRules.objects.get().tone_guidance, tone)
