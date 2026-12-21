import os
from hashlib import sha256
from unittest import skipUnless

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.utils import timezone

from .models import User


@skipUnless(os.environ.get('WASSUP_BROWSER_TESTS') == '1', 'Requires a built frontend and Playwright Chromium')
@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class AccountBrowserTests(StaticLiveServerTestCase):
    def test_owner_can_recover_then_withdraw_on_a_phone(self):
        from playwright.sync_api import expect, sync_playwright

        owner = User.objects.create_user('browser-owner', password='Honey-tree-947!', agreed_at=timezone.now())
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            page.goto(self.live_server_url + '/me/?section=settings')
            page.get_by_label('아이디', exact=True).fill(owner.username)
            page.get_by_label('비밀번호', exact=True).fill('Honey-tree-947!')
            page.get_by_role('button', name='로그인', exact=True).click()
            expect(page.get_by_role('heading', name='계정 설정')).to_be_visible()
            reminder = page.get_by_label('오래 대화하면 쉬어 가기 알림')
            reminder.uncheck()
            page.get_by_role('button', name='알림 설정 저장').click()
            expect(page.get_by_role('status')).to_contain_text('알림 설정을 저장했어요.')
            expect(reminder).not_to_be_checked()

            page.get_by_text('비밀번호 복구 코드', exact=True).click()
            page.get_by_label('코드를 발급받을 계정의 현재 비밀번호').fill('Honey-tree-947!')
            page.get_by_role('button', name='복구 코드 발급').click()
            expect(page.get_by_role('heading', name='내 복구 코드')).to_be_visible()
            code = page.locator('code').inner_text()
            self.assertEqual(len(code), 43)
            self.assertEqual(page.evaluate('document.documentElement.scrollWidth'), 390)
            page.get_by_role('link', name='계정 설정으로 돌아가기').click()
            expect(page.get_by_text(code, exact=True)).to_have_count(0)
            page.get_by_role('button', name='로그아웃').click()
            page.get_by_role('link', name='비밀번호를 잊었나요?').click()
            page.get_by_label('아이디', exact=True).fill(owner.username)
            page.get_by_label('복구 코드', exact=True).fill(code)
            page.get_by_label('새 비밀번호', exact=True).fill('Maple-river-628!')
            page.get_by_label('새 비밀번호 확인').fill('Maple-river-628!')
            page.get_by_role('button', name='비밀번호 재설정하기').click()
            expect(page.get_by_role('status')).to_contain_text('비밀번호를 재설정했어요.')
            page.get_by_label('아이디', exact=True).fill(owner.username)
            page.get_by_label('비밀번호', exact=True).fill('Maple-river-628!')
            page.get_by_role('button', name='로그인', exact=True).click()
            page.wait_for_url('**/feed/')
            page.goto(self.live_server_url + '/me/?section=settings')
            page.get_by_text('계정 삭제 안내 및 탈퇴', exact=True).click()
            page.get_by_label('탈퇴할 계정의 현재 비밀번호').fill('Maple-river-628!')
            page.get_by_label('내 계정과 개인 기록을 영구 삭제하는 데 동의해요.').check()
            page.get_by_role('button', name='영구 삭제하고 탈퇴하기').click()
            expect(page.get_by_role('status')).to_have_text('회원 탈퇴가 완료됐어요.')
            browser.close()
        self.assertFalse(User.objects.filter(pk=owner.pk).exists())

    def test_profile_names_take_as_many_emoji_as_the_server_saves(self):
        from playwright.sync_api import expect, sync_playwright

        owner = User.objects.create_user('emoji-owner', agreed_at=timezone.now())
        self.client.force_login(owner)
        saved = {}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            cookie = settings.SESSION_COOKIE_NAME
            page.context.add_cookies([{'name': cookie, 'value': self.client.cookies[cookie].value,
                                       'url': self.live_server_url}])
            page.goto(self.live_server_url + '/me/?section=edit')
            for label, limit in (('닉네임', 20), ('한 줄 소개', 80)):
                with self.subTest(label=label):
                    box = page.get_by_label(label, exact=True)
                    box.focus()
                    saved[label] = text = '🙂' * (limit - 2) + '가끝'
                    page.keyboard.insert_text(text + '초과')
                    expect(box).to_have_value(text)
                    box.evaluate('(el) => el.setSelectionRange(2, 2)')
                    page.keyboard.insert_text('추가')
                    expect(box).to_have_value(text)
            page.get_by_role('button', name='저장', exact=True).click()
            expect(page.get_by_text(saved['한 줄 소개'], exact=True)).to_be_visible()
            browser.close()
        owner.refresh_from_db()
        self.assertEqual((owner.nickname, owner.bio), (saved['닉네임'], saved['한 줄 소개']))

    def test_preference_line_keeps_its_end_when_typing_in_the_middle(self):
        from playwright.sync_api import expect, sync_playwright

        owner = User.objects.create_user('preference-owner', agreed_at=timezone.now())
        self.client.force_login(owner)
        text = '🙂' * 78 + '가끝'
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            cookie = settings.SESSION_COOKIE_NAME
            page.context.add_cookies([{'name': cookie, 'value': self.client.cookies[cookie].value,
                                       'url': self.live_server_url}])
            page.goto(self.live_server_url + '/me/?section=preferences')
            page.get_by_role('button', name='취향 추가').click()
            box = page.get_by_label('한 줄 취향', exact=True)
            box.focus()
            page.keyboard.insert_text(text + '초과')
            expect(box).to_have_value(text)
            box.evaluate('(el) => el.setSelectionRange(2, 2)')
            page.keyboard.insert_text('추가')
            expect(box).to_have_value(text)
            expect(page.locator('#preference-text-limit')).to_contain_text('(80/80)')
            browser.close()

    def test_reloading_the_recovery_code_page_keeps_the_code_valid(self):
        # WebKit can resubmit the form even after history.replaceState.
        for engine in ('chromium', 'webkit'):
            with self.subTest(browser=engine):
                self.check_recovery_reload(engine)

    def check_recovery_reload(self, engine):
        from playwright.sync_api import expect, sync_playwright

        owner = User.objects.create_user(f'reload-{engine}', password='Honey-tree-947!', agreed_at=timezone.now())
        self.client.force_login(owner)
        with sync_playwright() as playwright:
            if engine == 'webkit' and not os.path.isfile(playwright.webkit.executable_path):
                self.skipTest('Install Playwright WebKit for the POST reload check')
            browser = getattr(playwright, engine).launch()
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            cookie = settings.SESSION_COOKIE_NAME
            page.context.add_cookies([{'name': cookie, 'value': self.client.cookies[cookie].value,
                                       'url': self.live_server_url}])
            page.goto(self.live_server_url + '/me/?section=settings')
            page.get_by_text('비밀번호 복구 코드', exact=True).click()
            page.get_by_label('코드를 발급받을 계정의 현재 비밀번호').fill('Honey-tree-947!')
            page.get_by_role('button', name='복구 코드 발급').click()
            expect(page.get_by_role('heading', name='내 복구 코드')).to_be_visible()
            code = page.locator('code').inner_text()
            page.reload(wait_until='networkidle')
            self.assertEqual(page.url, self.live_server_url + '/me/?section=settings')
            expect(page.get_by_role('heading', name='계정 설정')).to_be_visible()
            browser.close()
        owner.refresh_from_db()
        self.assertEqual(owner.recovery_code_digest, sha256(code.encode()).hexdigest())
