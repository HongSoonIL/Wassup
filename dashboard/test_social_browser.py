"""Run after pnpm build with WASSUP_BROWSER_TESTS=1, Python Playwright and its Chromium installed."""

import os
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.test import override_settings
from django.utils import timezone

from chat.models import Friendship
from world.models import BUNDLED_PORTRAITS, Character, FeedPost, PostPhoto, ProfilePhoto, PublicationWeek


@skipUnless(os.environ.get('WASSUP_BROWSER_TESTS') == '1', 'Opt-in production frontend test')
class SocialBrowserTests(StaticLiveServerTestCase):
    def test_unified_directory_legacy_link_and_add_retry(self):
        from playwright.sync_api import expect, sync_playwright

        self.assertTrue((settings.FRONTEND_ASSETS / 'chat.js').is_file(), 'Run pnpm build in frontend first')
        user = get_user_model().objects.create_user('directory-browser')
        self.client.force_login(user)
        artist = Character.objects.create(name='서윤', age=22)
        barista = Character.objects.create(name='도현', age=23, status_message='긴 상태 메시지 ' * 6)
        Friendship.objects.create(user=get_user_model().objects.create_user('other'), character=artist)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={'width': 390, 'height': 844})
            cookie = settings.SESSION_COOKIE_NAME
            context.add_cookies([{'name': cookie, 'value': self.client.cookies[cookie].value, 'url': self.live_server_url}])
            page = context.new_page()
            page.goto(self.live_server_url + '/feed/')
            page.get_by_role('link', name='첫 친구 만나기').click()
            expect(page).to_have_url(self.live_server_url + '/home/#recommendations')
            mine = page.get_by_role('region', name='내 친구')
            recommended = page.get_by_role('region', name='추천 친구')
            expect(recommended).to_be_focused()
            expect(mine).to_contain_text('아직 추가한 친구가 없어요.')
            page.go_back()
            expect(page).to_have_url(self.live_server_url + '/feed/')
            page.route('**/api/characters/', lambda route: route.abort(), times=1)
            page.goto(self.live_server_url + '/discover/')
            expect(page).to_have_url(self.live_server_url + '/home/#recommendations')
            expect(page.get_by_role('alert')).to_be_visible()
            page.get_by_role('button', name='다시 시도').click()
            expect(recommended).to_be_focused()
            self.assertEqual(page.request.get(f'{self.live_server_url}/people/{artist.pk}/').status, 404)

            add = recommended.get_by_role('button', name='서윤 친구 추가')
            submissions = []

            def add_request(route):
                if route.request.method != 'POST':
                    route.continue_()
                    return
                submissions.append(route.request.post_data_json['character_id'])
                if len(submissions) == 1:
                    route.fulfill(status=503, json={'detail': '잠시 후 다시 시도해 주세요.'})
                else:
                    route.continue_()

            page.route('**/api/friends/', add_request)
            add.evaluate('(button) => { button.click(); button.click() }')
            expect(recommended.get_by_role('alert')).to_be_visible()
            expect(add).to_be_enabled()
            self.assertEqual(submissions, [artist.pk])
            add.click()
            profile = mine.get_by_role('link', name='서윤 프로필 보기')
            expect(profile).to_be_focused()
            expect(add).to_have_count(0)
            expect(recommended.get_by_role('button', name='도현 친구 추가')).to_be_visible()
            profile.click()
            expect(page).to_have_url(f'{self.live_server_url}/people/{artist.pk}/')
            page.go_back()
            expect(page).to_have_url(self.live_server_url + '/home/#recommendations')
            recommended.get_by_role('button', name='도현 친구 추가').click()
            expect(recommended).to_contain_text('지금은 추천할 새 친구가 없어요.')
            expect(mine.get_by_role('link')).to_have_count(2)
            self.assertEqual(submissions, [artist.pk, artist.pk, barista.pk])
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 390)
            browser.close()

    def test_likes_portraits_and_responsive_profile_covers(self):
        from playwright.sync_api import expect, sync_playwright

        self.assertTrue((settings.FRONTEND_ASSETS / 'chat.js').is_file(), 'Run pnpm build in frontend first')
        user = get_user_model().objects.create_user('social-browser')
        self.client.force_login(user)
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=folder))
        storage = FileSystemStorage(folder)
        self.enterContext(patch.object(PostPhoto._meta.get_field('image'), 'storage', storage))
        artist = Character.objects.create(name='서윤', age=22)
        barista = Character.objects.create(name='도현', age=23)
        for person in (artist, barista):
            Friendship.objects.create(user=user, character=person)
        portrait = (settings.BASE_DIR / BUNDLED_PORTRAITS[artist.name]).read_bytes()
        cover = (settings.BASE_DIR / 'frontend/src/design/assets/studio-print.webp').read_bytes()
        artist.profile_image.save('uploaded.webp', ContentFile(portrait))
        artist.background_image.save('background.webp', ContentFile(cover))
        artist.profile_photos.filter(bundled_portrait=artist.name).update(set_at=None, ai_generated=False)
        ProfilePhoto.objects.filter(character=barista).update(set_at=None)
        photo = PostPhoto.objects.create(character=artist, key='poster', image=ContentFile(cover, name='poster.webp'))
        stamp = timezone.now()
        FeedPost.objects.create(character=artist, week=PublicationWeek.objects.create(start=stamp.date()),
                                photo=photo, photo_alt='작업실 포스터', caption='포스터 인쇄', state='published',
                                published_at=stamp, publish_at=stamp)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={'width': 390, 'height': 844})
            cookie = settings.SESSION_COOKIE_NAME
            context.add_cookies([{'name': cookie, 'value': self.client.cookies[cookie].value, 'url': self.live_server_url}])
            page = context.new_page()
            page.goto(self.live_server_url + '/feed/')
            like = page.get_by_role('button', name='좋아요', exact=True)
            expect(like).to_have_attribute('aria-pressed', 'false')
            page.route('**/api/feed/*/like/**', lambda route: route.abort(), times=1)
            like.click()
            expect(page.get_by_role('alert')).to_contain_text('좋아요를 저장하지 못했어요.')
            expect(like).to_have_attribute('aria-pressed', 'false')
            page.get_by_role('button', name='다시 시도').click()
            expect(like).to_be_enabled()
            expect(like).to_have_attribute('aria-pressed', 'true')
            page.reload()
            expect(like).to_have_attribute('aria-pressed', 'true')
            page.locator('.feed-author').click()
            dialog = page.get_by_role('dialog', name='친구 프로필')
            profile_like = dialog.get_by_role('button', name='좋아요', exact=True)
            expect(profile_like).to_have_attribute('aria-pressed', 'true')
            profile_like.click()
            expect(profile_like).to_be_enabled()
            trigger = dialog.get_by_role('button', name='서윤 프로필 사진 보기, 2장')
            expect(dialog.get_by_role('button', name='프로필 사진 기록')).to_have_count(0)
            trigger.click()
            gallery = page.get_by_role('dialog', name='서윤의 프로필 사진')
            expect(gallery.get_by_role('img', name='서윤의 현재 프로필 사진')).to_be_visible()
            expect(gallery.get_by_text('AI 생성 사진')).to_be_visible()
            page.keyboard.press('ArrowRight')
            expect(gallery.get_by_role('img', name='서윤의 지난 프로필 사진')).to_be_visible()
            expect(gallery.get_by_text('지난 프로필 사진', exact=True)).to_be_visible()
            expect(gallery.get_by_text('AI 생성 사진')).to_have_count(0)
            page.keyboard.press('ArrowLeft')
            expect(gallery.get_by_role('img', name='서윤의 현재 프로필 사진')).to_be_visible()
            page.keyboard.press('Escape')
            expect(gallery).not_to_be_visible()
            expect(trigger).to_be_focused()
            dialog.get_by_role('button', name='프로필 닫기').click()
            expect(like).to_have_attribute('aria-pressed', 'false')

            for width in (320, 390, 1280):
                page.set_viewport_size({'width': width, 'height': 844})
                for person in (artist, barista):
                    with self.subTest(width=width, uploaded=person == artist):
                        page.goto(f'{self.live_server_url}/people/{person.pk}/')
                        hero = page.locator('.profile-hero')
                        cover_element = hero.locator('.profile-cover')
                        if person == artist:
                            expect(cover_element).to_be_visible()
                            box = cover_element.bounding_box()
                            chat_box = hero.get_by_role('link', name='대화하기').bounding_box()
                            self.assertGreaterEqual(chat_box['y'], box['y'] + box['height'])
                        else:
                            expect(cover_element).to_have_count(0)
                        chat_box = hero.get_by_role('link', name='대화하기').bounding_box()
                        self.assertLessEqual(chat_box['x'] + chat_box['width'], width)
                        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width)
            page.get_by_role('button', name='도현 프로필 사진 보기, 1장').click()
            gallery = page.get_by_role('dialog', name='도현의 프로필 사진')
            expect(gallery.get_by_role('img', name='도현의 현재 프로필 사진')).to_be_visible()
            expect(gallery.get_by_role('button', name='더 이전 사진')).to_be_disabled()
            page.goto(f'{self.live_server_url}/people/{artist.pk}/')
            cover_button = page.get_by_role('button', name='서윤 배경 사진 · 사진 확대')
            cover_button.click()
            cover_dialog = page.get_by_role('dialog', name='사진 원본')
            expect(cover_dialog.get_by_role('img', name='서윤 배경 사진')).to_be_visible()
            page.go_back()
            expect(cover_dialog).not_to_be_visible()
            expect(cover_button).to_be_focused()
            page.route(f'**/api/characters/{artist.pk}/background/', lambda route: route.abort(), times=1)
            page.reload()
            expect(page.locator('.profile-hero')).to_be_visible()
            expect(page.locator('.profile-cover')).to_have_count(0)
            browser.close()
