"""Run after pnpm build with WASSUP_BROWSER_TESTS=1 and Playwright Chromium installed."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.test import override_settings
from django.utils import timezone

from chat.models import Friendship, Message
from chat.serialization import message_json
from world.models import Character, FeedPost, PostPhoto, PublicationWeek


@skipUnless(os.environ.get('WASSUP_BROWSER_TESTS') == '1', 'Opt-in production frontend test')
@override_settings(DEBUG=True, LLM_BACKEND='fake', CHAT_DAILY_MESSAGE_LIMIT=100,
                   CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class MessageBrowserTests(StaticLiveServerTestCase):
    def test_mixed_korean_and_emoji_survive_chat_and_post_limits(self):
        from playwright.sync_api import expect, sync_playwright

        user = get_user_model().objects.create_user('mixed-text')
        self.client.force_login(user)
        room = Friendship.objects.create(user=user, character=Character.objects.create(name='도현', age=23))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page()
            cookie = settings.SESSION_COOKIE_NAME
            page.context.add_cookies([{'name': cookie, 'value': self.client.cookies[cookie].value,
                                       'url': self.live_server_url}])
            page.route_web_socket('**/ws/chat/**', lambda socket: None)
            for path, label, limit, button in [(f'/chat/{room.pk}/', '메시지', 1000, '메시지 보내기'),
                                               ('/feed/', '내 일상 쓰기', 4000, '올리기')]:
                with self.subTest(path=path):
                    page.goto(self.live_server_url + path)
                    box = page.get_by_role('textbox', name=label, exact=True)
                    box.focus()
                    text = '가' * (limit - 2) + '🙂끝'
                    page.keyboard.insert_text(text + '초과')
                    expect(box).to_have_value(text)
                    box.evaluate('(el) => el.setSelectionRange(1, 1)')
                    page.keyboard.insert_text('추가')
                    expect(box).to_have_value(text)
                    page.get_by_role('button', name=button, exact=True).click()
                    expect(box).to_have_value('')
                    page.reload()
                    expect(page.get_by_text(text, exact=True)).to_be_visible()
            browser.close()

    def test_message_shell_room_history_and_mobile_navigation(self):
        from playwright.sync_api import expect, sync_playwright

        self.assertTrue((settings.FRONTEND_ASSETS / 'chat.js').is_file(), 'Run pnpm build in frontend first')
        user = get_user_model().objects.create_user('message-browser')
        self.client.force_login(user)
        artist = Character.objects.create(name='서윤', age=22)
        first = Friendship.objects.create(user=user, character=artist)
        second = Friendship.objects.create(user=user, character=Character.objects.create(name='도현', age=23))
        Message.objects.create(room=second, sender='user', text='두 번째 채팅방')
        for index in range(40):
            Message.objects.create(room=first, sender='user', text=f'스크롤 확인 {index + 1}')

        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(PostPhoto._meta.get_field('image'), 'storage', FileSystemStorage(folder)))
        cover = (settings.BASE_DIR / 'frontend/src/design/assets/studio-print.webp').read_bytes()
        photo = PostPhoto.objects.create(character=artist, key='poster', image=ContentFile(cover, name='poster.webp'))
        now = timezone.now()
        post = FeedPost.objects.create(character=artist, week=PublicationWeek.objects.create(start=now.date()),
                                       photo=photo, caption='포스터 인쇄', state='published', published_at=now,
                                       publish_at=now)
        reply = '실시간으로 받은 답장'

        def incoming_event():
            try:
                message = Message.objects.create(room=first, sender='character', text=reply)
                return json.dumps({'type': 'message.new', 'message': message_json(message)})
            finally:
                connection.close()

        output = os.environ.get('WASSUP_MESSAGE_BROWSER_OUTPUT')
        measurements = {}

        def capture(page, name):
            measurements[name] = page.evaluate('''() => {
                const selectors = ['.user-nav', '.ws-page-title', '.shell', '.side', '.side-heading',
                    '.friend-row', '.inbox-placeholder', '.chat-pane', '.thread', '.foot'];
                return Object.fromEntries(selectors.map(selector => [selector,
                    Array.from(document.querySelectorAll(selector), node => {
                        const {x, y, width, height} = node.getBoundingClientRect();
                        return {x, y, width, height};
                    })]));
            }''')
            if output:
                page.screenshot(path=Path(output) / f'{name}.png')
            return measurements[name]

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={'width': 1280, 'height': 900}, reduced_motion='reduce')
            cookie = settings.SESSION_COOKIE_NAME
            context.add_cookies([{'name': cookie, 'value': self.client.cookies[cookie].value, 'url': self.live_server_url}])
            page = context.new_page()
            sockets = {}
            page.route_web_socket('**/ws/chat/**', lambda socket: sockets.update({socket.url: socket}))
            inbox = self.live_server_url + '/messages/'
            first_path = f'/chat/{first.pk}/'
            second_path = f'/chat/{second.pk}/'
            first_row = page.locator(f'.friend-row[href="{first_path}"]')
            second_row = page.locator(f'.friend-row[href="{second_path}"]')
            composer = page.get_by_role('textbox', name='메시지')
            thread = page.get_by_role('region', name='대화 내용')
            room_requests = []
            page.on('request', lambda request: room_requests.append(request.url)
                    if request.url == self.live_server_url + first_path else None)

            page.route('**/api/friends/', lambda route: route.fulfill(json={'friends': []}), times=1)
            page.goto(inbox)
            expect(page.get_by_role('link', name='첫 친구 만나기')).to_be_visible()
            page.goto(inbox)
            expect(first_row).to_be_visible()
            expect(second_row).to_be_visible()
            expect(page.locator('#root')).to_have_attribute('data-break-reminder', str(user.pk))
            empty = capture(page, 'desktop-empty')
            shell = page.locator('.shell').element_handle()
            first_row.focus()
            page.keyboard.press('Enter')
            expect(page).to_have_url(self.live_server_url + first_path)
            expect(first_row).to_have_attribute('aria-current', 'page')
            expect(first_row).to_be_focused()
            expect(thread.get_by_text('스크롤 확인 40', exact=True)).to_be_visible()
            expect(page.get_by_text('AI 친구 · 샘플 답장', exact=True)).to_be_visible()
            self.assertEqual(room_requests, [])
            selected = capture(page, 'desktop-selected')
            for selector in ('.user-nav', '.ws-page-title', '.shell', '.side', '.side-heading', '.friend-row'):
                self.assertEqual(empty[selector], selected[selector], selector)
            self.assertTrue(shell.evaluate('(element) => element.isConnected'))
            self.assertEqual(empty['.inbox-placeholder'], selected['.chat-pane'])

            second_row.click()
            expect(thread.get_by_text('두 번째 채팅방')).to_be_visible()
            page.go_back()
            expect(first_row).to_have_attribute('aria-current', 'page')
            page.go_back()
            expect(page).to_have_url(inbox)
            expect(first_row).to_be_focused()
            page.go_forward()
            expect(first_row).to_have_attribute('aria-current', 'page')

            thread.focus()
            page.keyboard.press('Home')
            page.wait_for_function('document.querySelector(".thread").scrollTop === 0')
            page.get_by_role('button', name='이전 대화 보기').click()
            expect(thread.get_by_text('스크롤 확인 1', exact=True)).to_be_attached()
            expect(composer).to_be_in_viewport()
            socket_url = self.live_server_url.replace('http:', 'ws:') + f'/ws/chat/{first.pk}/'
            with ThreadPoolExecutor(max_workers=1) as executor:
                sockets[socket_url].send(executor.submit(incoming_event).result())
            expect(first_row).to_contain_text(reply)
            page.get_by_role('button', name='새 메시지 보기').click()
            expect(thread.get_by_text(reply)).to_be_in_viewport()

            profile = page.get_by_role('button', name='친구 정보')
            profile.click()
            dialog = page.get_by_role('dialog', name='서윤 프로필')
            expect(dialog).to_be_visible()
            page.set_viewport_size({'width': 1000, 'height': 480})
            dialog.locator('.profile-settings > summary').click()
            content = dialog.get_by_role('region', name='프로필 내용')
            close = dialog.get_by_role('button', name='프로필 닫기')
            close_box = close.bounding_box()
            self.assertGreater(content.evaluate('el => el.scrollHeight - el.clientHeight'), 0)
            content.evaluate('el => el.scrollTop = el.scrollHeight')
            self.assertGreater(content.evaluate('el => el.scrollTop'), 0)
            self.assertEqual(close.bounding_box(), close_box)
            self.assertEqual(dialog.evaluate('el => el.scrollTop'), 0)
            page.set_viewport_size({'width': 1280, 'height': 900})
            page.keyboard.press('Escape')
            expect(dialog).not_to_be_visible()
            expect(profile).to_be_focused()
            profile.click()
            dialog.get_by_role('link', name='서윤에게 이 게시물로 답장하기').click()
            quote_url = self.live_server_url + first_path + f'?source_post={post.pk}'
            expect(page).to_have_url(quote_url)
            expect(page.locator('.quote-draft')).to_contain_text(post.caption)
            second_row.click()
            expect(page).to_have_url(self.live_server_url + second_path)
            page.go_back()
            expect(page).to_have_url(quote_url)
            expect(page.locator('.quote-draft')).to_contain_text(post.caption)
            composer.fill('포스터')
            composer.press('Shift+Enter')
            expect(composer).to_have_value('포스터\n')
            expect(page.get_by_role('button', name='메시지 보내기')).to_be_enabled()
            composer.press('Enter')
            expect(thread.get_by_text('포스터', exact=True)).to_be_visible()
            expect(page).to_have_url(self.live_server_url + first_path)
            page.reload()
            expect(thread.get_by_text('포스터', exact=True)).to_be_visible()
            expect(first_row).to_have_attribute('aria-current', 'page')
            expect(page.locator('#root')).to_have_attribute('data-break-reminder', str(user.pk))
            expect(page.get_by_text('AI 친구 · 샘플 답장', exact=True)).to_be_visible()
            deep_link = capture(page, 'desktop-deep-link')
            for selector in ('.user-nav', '.ws-page-title', '.shell', '.side', '.side-heading', '.friend-row'):
                self.assertEqual(empty[selector], deep_link[selector], selector)

            page.set_viewport_size({'width': 390, 'height': 844})
            page.goto(inbox)
            expect(first_row).to_be_visible()
            expect(page.get_by_role('heading', name='메시지', exact=True)).to_be_visible()
            expect(page.get_by_role('navigation', name='서비스 메뉴')).to_be_visible()
            expect(composer).not_to_be_visible()
            mobile_list = capture(page, 'mobile-list')
            first_row.click()
            back = page.get_by_role('link', name='대화 목록')
            expect(back).to_be_focused()
            expect(first_row).not_to_be_visible()
            expect(composer).to_be_in_viewport()
            expect(thread.get_by_text('포스터', exact=True)).to_be_in_viewport()
            mobile_room = capture(page, 'mobile-room')
            self.assertGreater(mobile_list['.side'][0]['height'], 0)
            self.assertEqual(mobile_room['.chat-pane'][0], {'x': 0, 'y': 0, 'width': 390, 'height': 844})
            composer.fill('작은 화면')
            page.set_viewport_size({'width': 390, 'height': 520})
            expect(composer).to_be_in_viewport()
            expect(composer).to_have_value('작은 화면')
            page.set_viewport_size({'width': 390, 'height': 844})
            back.press('Enter')
            expect(page).to_have_url(inbox)
            expect(first_row).to_be_focused()
            page.go_forward()
            expect(back).to_be_visible()
            page.go_back()
            expect(first_row).to_be_visible()
            page.goto(self.live_server_url + f'/chat/from-post/{post.pk}/')
            expect(page).to_have_url(quote_url)
            expect(page.locator('.quote-draft')).to_contain_text(post.caption)
            back.click()
            expect(page).to_have_url(inbox)
            page.go_back()
            expect(page.locator('.quote-draft')).to_contain_text(post.caption)
            page.wait_for_load_state('networkidle')
            browser.close()

        self.assertTrue(Message.objects.filter(room=first, source_post=post, text='포스터').exists())
        if output:
            (Path(output) / 'geometry.json').write_text(json.dumps(measurements, indent=2) + '\n')
