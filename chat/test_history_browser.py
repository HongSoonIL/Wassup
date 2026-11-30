"""Run the member-facing history workflow against the built frontend."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings

from memory.models import Memory, RoomMemoryState
from world.models import Character

from .models import Friendship, Message
from .serialization import message_json
from .test_proactive import CHANNELS
from .test_user_photos import upload


@skipUnless(os.environ.get('WASSUP_BROWSER_TESTS') == '1', 'Opt-in production frontend test')
@override_settings(DEBUG=True, LLM_BACKEND='fake', CHANNEL_LAYERS=CHANNELS, CHAT_DAILY_MESSAGE_LIMIT=100)
class HistoryBrowserTests(StaticLiveServerTestCase):
    def test_cancel_clear_and_continue_in_existing_tabs(self):
        from playwright.sync_api import expect, sync_playwright

        self.assertTrue((settings.FRONTEND_ASSETS / 'chat.js').is_file(), 'Run pnpm build first')
        owner = get_user_model().objects.create_user('history-browser')
        character = Character.objects.create(name='도현', age=23)
        room = Friendship.objects.create(user=owner, character=character, proactive_enabled=True)
        other = Friendship.objects.create(user=owner, character=Character.objects.create(name='서윤', age=22))
        other.messages.create(sender='character', text='다른 방의 기록')
        RoomMemoryState.objects.create(room=room, enabled=True, results_enabled=True)
        oldest = room.messages.create(sender='user', text='스크롤 위쪽의 이전 대화')
        Memory.objects.create(source=oldest, kind='preference', text='지울 기억')
        Message.objects.bulk_create([Message(room=room, sender='user', text=f'이전 대화 {index}') for index in range(33)])
        self.client.force_login(owner)
        self.enterContext(override_settings(PRIVATE_PHOTO_ROOT=Path(self.enterContext(TemporaryDirectory()))))
        sent = self.client.post(f'/api/rooms/{room.pk}/messages/', {'photo': upload()})
        self.assertEqual(sent.status_code, 201)
        photo_message = Message.objects.select_related('room').get(pk=sent.json()['id'])
        old_photo_event = {'type': 'message.new', 'message': message_json(photo_message), 'history_revision': 0}
        old_photo_url = self.live_server_url + old_photo_event['message']['attachment']['photo_url']
        room_url = self.live_server_url + f'/chat/{room.pk}/'
        profile_url = self.live_server_url + f'/people/{character.pk}/'
        cookie = settings.SESSION_COOKIE_NAME
        session = {'name': cookie, 'value': self.client.cookies[cookie].value, 'url': self.live_server_url}

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={'width': 1280, 'height': 900})
            context.add_cookies([session])
            chat = context.new_page()
            sockets = []
            chat.route_web_socket('**/ws/chat/**', lambda socket: sockets.append(socket))
            chat.goto(room_url)
            thread = chat.get_by_role('region', name='대화 내용')
            expect(thread.get_by_text('이전 대화 32', exact=True)).to_be_visible()
            chat.get_by_role('button', name='이전 대화 보기').click()
            expect(thread.get_by_text(oldest.text, exact=True)).to_be_attached()

            chat.get_by_role('button', name='친구 정보').click()
            chat_profile = chat.get_by_role('dialog', name='도현 프로필')
            chat_profile.get_by_text('대화 설정과 기억', exact=True).click()
            chat_profile.get_by_role('button', name='대화 기록 삭제', exact=True).click()
            confirm = chat.get_by_role('dialog', name='도현 대화 기록 삭제')
            expect(confirm).to_contain_text('복구할 수 없어요')
            expect(confirm).to_contain_text('친구 관계와 대화 설정은 유지돼요')
            confirm.get_by_role('button', name='취소').click()
            expect(confirm).not_to_be_visible()
            expect(chat_profile).to_be_visible()
            chat.keyboard.press('Escape')
            expect(chat_profile).not_to_be_visible()
            expect(thread.get_by_text(oldest.text, exact=True)).to_be_attached()

            # Hold an actual send receipt across deletion to test late HTTP completion.
            delayed = []

            def intercept(route):
                if route.request.method == 'POST':
                    delayed.append((route, route.fetch()))
                else:
                    route.continue_()

            messages_pattern = f'**/api/rooms/{room.pk}/messages/'
            chat.route(messages_pattern, intercept)
            composer = chat.get_by_role('textbox', name='메시지')
            composer.fill('응답이 늦은 이전 전송')
            composer.press('Enter')
            expect(chat.get_by_text('메시지를 보내는 중…')).to_be_visible()

            # A separate context has no BroadcastChannel connection to the deleting tab.
            # Its socket is intentionally idle, so the polling recovery must close out the photo.
            polling_context = browser.new_context(viewport={'width': 390, 'height': 844})
            polling_context.add_cookies([session])
            polling_tab = polling_context.new_page()
            polling_tab.route_web_socket('**/ws/chat/**', lambda socket: None)
            polling_tab.goto(room_url)
            polling_tab.get_by_role('button', name='대화에 보낸 사진 · 사진 확대').click()
            viewer = polling_tab.get_by_role('dialog', name='사진 원본')
            expect(viewer.get_by_role('img')).to_be_visible()

            profile = context.new_page()
            profile.goto(profile_url)
            profile.get_by_text('대화 설정과 기억', exact=True).click()
            profile.get_by_role('button', name='대화 기억', exact=True).click()
            expect(profile.get_by_text('지울 기억', exact=True)).to_be_visible()
            expect(profile.get_by_role('button', name='친구 삭제', exact=True)).to_be_visible()
            profile.get_by_role('button', name='대화 기록 삭제', exact=True).click()
            standalone = profile.get_by_role('dialog', name='도현 대화 기록 삭제')
            confirm_button = standalone.get_by_role('button', name='대화 기록 삭제', exact=True)
            expect(confirm_button).to_be_enabled()
            output = os.environ.get('WASSUP_HISTORY_BROWSER_OUTPUT')
            if output:
                profile.screenshot(path=Path(output) / 'history-confirmation.png')
            confirm_button.click()
            expect(profile.get_by_text('대화 기록을 삭제했어요.')).to_be_visible()
            expect(profile.get_by_text('아직 저장한 기억이 없어요.')).to_be_visible()
            expect(profile.get_by_role('checkbox', name='먼저 연락받기')).to_be_checked()
            expect(profile.get_by_text('지울 기억', exact=True)).not_to_be_attached()
            expect(profile).to_have_url(profile_url)

            chat.bring_to_front()
            expect(thread.get_by_text('첫 메시지를 보내 보세요.', exact=True)).to_be_visible()
            expect(chat.get_by_role('button', name='이전 대화 보기')).not_to_be_attached()
            expect(composer).to_have_value('')
            expect(chat.locator(f'.friend-row[href="/chat/{other.pk}/"]')).to_contain_text('다른 방의 기록')
            self.assertEqual(len(delayed), 1)
            route, old_receipt = delayed.pop()
            self.assertEqual(old_receipt.status, 201)
            route.fulfill(response=old_receipt)
            chat.unroute(messages_pattern, intercept)
            sockets[0].send(json.dumps(old_photo_event))
            sockets[0].send(json.dumps({'type': 'typing.start', 'history_revision': 0}))
            expect(thread.get_by_text('응답이 늦은 이전 전송', exact=True)).not_to_be_attached()
            expect(thread.locator(f'[data-message-id="{photo_message.pk}"]')).not_to_be_attached()
            expect(thread.get_by_text('도현 답장 입력 중')).not_to_be_attached()
            expect(thread.get_by_text('첫 메시지를 보내 보세요.', exact=True)).to_be_visible()
            self.assertEqual(context.request.get(old_photo_url).status, 404)

            polling_tab.bring_to_front()
            expect(viewer.get_by_role('img')).not_to_be_attached(timeout=8000)
            polling_tab.get_by_role('button', name='사진 닫기').click()
            expect(polling_tab.get_by_text('첫 메시지를 보내 보세요.', exact=True)).to_be_visible()

            chat.bring_to_front()
            composer.fill('새 대화는 같은 방으로')
            composer.press('Enter')
            expect(thread.get_by_text('새 대화는 같은 방으로', exact=True)).to_be_visible()
            expect(chat).to_have_url(room_url)
            if output:
                chat.screenshot(path=Path(output) / 'history-restarted.png')
            browser.close()
