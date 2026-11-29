from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from PIL import Image

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db import OperationalError, connection, connections, transaction
from django.test import TransactionTestCase, override_settings

from . import publication
from .clock import KST
from .daylife import approve_day, ensure_day, save_day
from .models import Character, FeedPost, Persona, PostPhoto, PublicationWeek, State
from .weekly import contexts_for


NOW = datetime(2027, 4, 19, 9, tzinfo=KST)
DAY = timedelta(days=1)


def block(state, start, end):
    return {'state': state, 'start': start, 'end': end, 'activity': '승인된 일과'}


@override_settings(LLM_BACKEND='fake')
class DayPublicationTests(TransactionTestCase):
    def setUp(self):
        self.editor = get_user_model().objects.create_user('weekly-editor')
        self.friend = Character.objects.create(name='도현', age=23)
        self.artist = Character.objects.create(name='서윤', age=22)
        for character in (self.friend, self.artist):
            Persona.objects.create(character=character, personality='차분함', speech_rules='짧게 이야기한다')
        self.enterContext(patch('world.publication.world_now', return_value=NOW))

    def save(self, day, diary, slots, *, known_at=NOW, approve=True):
        with patch('world.daylife.world_now', return_value=known_at):
            draft = ensure_day(self.friend, day)
            edited = save_day(draft.pk, draft.revision, diary=diary, slots=slots, user=self.editor)
            return approve_day(edited.pk, edited.revision, user=self.editor) if approve else edited

    def make_post(self):
        folder = self.enterContext(TemporaryDirectory())
        storage = FileSystemStorage(location=folder)
        self.enterContext(patch.object(PostPhoto._meta.get_field('image'), 'storage', storage))
        file = BytesIO()
        Image.new('RGB', (2, 2)).save(file, format='PNG')
        asset = PostPhoto.objects.create(character=self.friend, key='cafe', alt='카페 창가')
        asset.image.save('cafe.png', ContentFile(file.getvalue()))
        week = PublicationWeek.objects.create(start=NOW.date(), generation='ready', revision=1)
        return week.posts.create(
            character=self.friend, photo=asset, photo_alt=asset.alt,
            event_at=NOW.replace(hour=12), publish_at=NOW.replace(hour=14),
            caption='커피 마심', public_facts=['창가에서 커피를 마셨다.'],
        )

    def test_weekly_input_uses_only_approved_character_days_and_keeps_fallbacks(self):
        start = NOW.date()
        for weekday in range(7):
            self.friend.routines.create(weekday=weekday, start_time=time(17), end_time=time(0),
                                        state=State.SLEEP, activity='주간 기본 수면')
        self.save(start, '확정된 첫 날', [block(State.CLASS, '10:00', '11:00'), block(State.SLEEP, '22:00', '24:00')])
        self.save(start, '편집 중인 일기', [block(State.SLEEP, '00:00', '24:00')], approve=False)
        self.save(start + DAY, '빈 일과도 승인할 수 있다', [])
        self.save(start + 2 * DAY, '승인 전 일기', [], approve=False)
        self.save(start + 3 * DAY, '조회 시각 이후 승인', [], known_at=NOW + timedelta(microseconds=1))
        self.save(start + 7 * DAY, '다음 주 일기', [])

        contexts = {c['character']['name']: c for c in contexts_for(start, [], NOW.astimezone(UTC))}
        friend = contexts[self.friend.name]
        self.assertEqual(friend['approved_diaries'], [
            {'date': start.isoformat(), 'diary': '확정된 첫 날'},
            {'date': (start + DAY).isoformat(), 'diary': '빈 일과도 승인할 수 있다'},
        ])
        self.assertEqual(contexts[self.artist.name]['approved_diaries'], [])
        windows = friend['publish_windows']
        self.assertEqual(windows[start.isoformat()], [['09:00:00', '10:00:00'], ['11:00:00', '22:00:00']])
        self.assertEqual(windows[(start + DAY).isoformat()], [['00:00:00', '24:00']])
        for offset in (2, 3):
            self.assertEqual(windows[(start + offset * DAY).isoformat()], [['00:00:00', '17:00:00']])
        self.assertNotIn('편집 중', str(friend))
        self.assertNotIn('승인 전', str(friend))

    def test_diary_changed_during_generation_requires_a_fresh_review(self):
        week = PublicationWeek.objects.create(start=NOW.date())
        self.save(week.start, '이전 확정 일기', [])
        sent = []

        def propose(context):
            sent.append(context)
            if context['character']['id'] == self.friend.pk:
                self.save(week.start, '새로 확정한 일기', [])
            return {'candidates': []}

        with patch('llm.weekly.propose', side_effect=propose):
            publication.generate_week(week.pk)
        self.assertEqual(len(sent), 2)
        friend = next(context for context in sent if context['character']['id'] == self.friend.pk)
        self.assertEqual(friend['approved_diaries'][0]['diary'], '이전 확정 일기')
        week.refresh_from_db()
        self.assertEqual(week.generation, 'failed')
        self.assertIn('일기가 바뀌었어요', week.generation_error)
        self.assertFalse(week.posts.exists())

    def test_approval_rechecks_sleep_at_event_and_class_at_publication(self):
        post = self.make_post()
        for slot in (block(State.SLEEP, '12:00', '13:00'), block(State.CLASS, '14:00', '15:00')):
            self.save(NOW.date(), '바뀐 일과', [slot])
            with self.subTest(slot=slot), self.assertRaises(publication.ReviewError) as blocked:
                publication.approve(post.week_id, 1, self.editor)
            self.assertEqual(blocked.exception.body['posts'], [{'post_id': post.pk, 'issues': ['schedule_conflict']}])
        post.refresh_from_db()
        self.assertEqual(post.state, FeedPost.State.DRAFT)
        self.save(NOW.date(), '수업 시간이 바뀜', [block(State.CLASS, '12:00', '14:00')])
        self.assertEqual(len(publication.approve(post.week_id, 1, self.editor)['scheduled']), 1)

    def test_dispatch_rechecks_approval_after_photo_read_starts(self):
        post = self.make_post()
        published = post.week.posts.create(
            character=self.friend, publish_at=NOW, published_at=NOW, state=FeedPost.State.PUBLISHED,
        )
        publication.approve(post.week_id, 1, self.editor)
        reading, release = Event(), Event()
        open_image = Image.open

        def read_image(*args, **kwargs):
            reading.set()
            if not release.wait(timeout=5):
                raise AssertionError('day approval did not finish before image read')
            return open_image(*args, **kwargs)

        def dispatch():
            try:
                publication.dispatch_publications(post.publish_at)
            finally:
                connections.close_all()

        with patch('world.publication.Image.open', side_effect=read_image), ThreadPoolExecutor() as pool:
            future = pool.submit(dispatch)
            try:
                self.assertTrue(reading.wait(timeout=5))
                self.save(NOW.date(), '새 수업 공지', [block(State.CLASS, '14:00', '15:00')],
                          known_at=post.publish_at - timedelta(seconds=1))
            finally:
                release.set()
            future.result(timeout=5)
        post.refresh_from_db()
        published.refresh_from_db()
        self.assertEqual((published.state, published.version, published.published_at), ('published', 1, NOW))
        self.assertEqual((post.state, post.version, post.approved_version, post.published_at), ('draft', 2, None, None))
        self.assertEqual((post.event_at, post.publish_at), (NOW.replace(hour=12), NOW.replace(hour=14)))
        self.assertIn('다시 검토', post.last_error)
        self.assertEqual(post.week.revision, 3)
        self.assertEqual(post.versions.get(version=2).snapshot['caption'], post.caption)

        edit_at = post.publish_at
        revised_publish = edit_at + timedelta(hours=1)
        with patch('world.publication.world_now', return_value=edit_at):
            revised = publication.edit(post.week_id, post.pk, 3, {'publish_at': revised_publish}, version=2)
            publication.approve(post.week_id, revised['revision'], self.editor)
        publication.dispatch_publications(revised_publish)
        post.refresh_from_db()
        self.assertEqual((post.state, post.published_at), ('published', revised_publish))

    def test_late_dispatch_waits_for_uncommitted_day_and_rechecks_actual_kst_slot(self):
        post = self.make_post()
        publication.approve(post.week_id, 1, self.editor)
        release = NOW.replace(hour=15)

        def dispatch_with_lock_timeout():
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '500ms'")
                    publication.dispatch_publications(release.astimezone(UTC))
            finally:
                connections.close_all()

        # A newly approved row is still invisible to the other connection until commit.
        with transaction.atomic(), ThreadPoolExecutor() as pool:
            self.save(NOW.date(), '늦은 수업', [block(State.CLASS, '15:00', '16:00')], known_at=release)
            with self.assertRaises(OperationalError) as blocked:
                pool.submit(dispatch_with_lock_timeout).result(timeout=5)
            self.assertEqual(blocked.exception.__cause__.sqlstate, '55P03')  # lock_not_available
            post.refresh_from_db()
            self.assertEqual(post.state, FeedPost.State.SCHEDULED)

        publication.dispatch_publications(release.astimezone(UTC))
        post.refresh_from_db()
        self.assertEqual(post.state, FeedPost.State.DRAFT)
        self.assertEqual(post.publish_at, NOW.replace(hour=14))
