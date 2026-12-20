from datetime import timedelta
from importlib import import_module
from tempfile import TemporaryDirectory

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from chat.models import Friendship
from world.models import BUNDLED_PORTRAITS, Character, FeedLike, FeedPost, PostPhoto, ProfilePhoto, PublicationWeek


class SocialApiTests(TestCase):
    def setUp(self):
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(TemporaryDirectory())))
        self.artist = Character.objects.create(name='서윤', age=22, major='디자인')
        self.a = get_user_model().objects.create_user('reader-a')
        self.b = get_user_model().objects.create_user('reader-b')
        self.room = Friendship.objects.create(user=self.a, character=self.artist)
        Friendship.objects.create(user=self.b, character=self.artist)
        self.client.force_login(self.a)
        self.other = Client()
        self.other.force_login(self.b)
        self.profile = f'/api/characters/{self.artist.pk}/profile/'
        self.history = reverse('character-profile-images', args=[self.artist.pk])
        stamp = timezone.now() - timedelta(minutes=5)
        self.post = FeedPost.objects.create(
            character=self.artist, week=PublicationWeek.objects.create(start=stamp.date()),
            state='published', publish_at=stamp, published_at=stamp, caption='오늘의 포스터',
            photo=PostPhoto.objects.create(key='poster', character=self.artist, image='photos/poster.webp'),
        )
        self.like = reverse('feed-like', args=[self.post.pk])

    def test_likes_are_account_scoped_and_idempotent_in_feed_and_profile(self):
        self.assertEqual(Client().post(self.like).status_code, 401)
        self.assertEqual(self.client.get(self.like).status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.a)
        self.assertEqual(csrf.post(self.like).status_code, 403)
        self.assertEqual(self.client.post(self.like).status_code, 201)
        self.assertEqual(self.client.post(self.like).status_code, 200)
        self.assertEqual(self.other.delete(self.like).status_code, 204)
        self.assertEqual(FeedLike.objects.count(), 1)
        for url in ['/api/feed/', self.profile]:
            mine = self.client.get(url).json()['posts'][0]
            theirs = self.other.get(url).json()['posts'][0]
            self.assertIs(mine.pop('liked'), True)
            self.assertIs(theirs.pop('liked'), False)
            self.assertEqual(mine, theirs)
            self.assertFalse({'likes', 'like_count', 'liked_by'} & mine.keys())
        self.assertEqual(self.other.post(self.like).status_code, 201)
        self.assertEqual(self.client.delete(self.like).status_code, 204)
        self.assertEqual(self.client.delete(self.like).status_code, 204)
        self.assertTrue(self.other.get(self.profile).json()['posts'][0]['liked'])
        self.b.delete()
        self.assertFalse(FeedLike.objects.exists())

    def test_like_checks_friend_and_publication_on_each_write(self):
        self.assertEqual(self.client.post(self.like + '?version=2').status_code, 404)
        self.assertEqual(self.client.post(self.like + '?version=1').status_code, 201)
        for fields in [
            {'state': 'draft'}, {'state': 'skipped'}, {'published_at': None},
            {'published_at': timezone.now() + timedelta(days=1)}, {'photo': None},
        ]:
            with self.subTest(fields=fields):
                post = FeedPost.objects.filter(pk=self.post.pk)
                post.update(**fields)
                self.assertEqual(self.other.post(self.like).status_code, 404)
                self.assertEqual(self.client.delete(self.like).status_code, 404)
                self.assertEqual(self.client.get(self.profile).json()['posts'], [])
                post.update(state='published', published_at=self.post.published_at, photo=self.post.photo)
        self.room.delete()
        self.assertEqual(self.client.delete(self.like).status_code, 404)
        self.assertEqual(self.client.post(self.like).status_code, 404)
        self.assertEqual(self.other.get(self.profile).json()['posts'][0]['liked'], False)

    def test_portrait_history_matches_admin_upload_and_guards_every_image(self):
        history = self.client.get(self.profile).json()['profile_images_url']
        current, = self.client.get(history).json()['photos']
        self.assertTrue(current['current'])
        self.assertEqual(self.other.get(history).json()['photos'], [current])
        face = (settings.BASE_DIR / BUNDLED_PORTRAITS[self.artist.name]).read_bytes()
        self.assertEqual(b''.join(self.client.get(current['url']).streaming_content), face)

        editor = Client()
        editor.force_login(get_user_model().objects.create_superuser('editor'))
        admin = reverse('admin:world_character_change', args=[self.artist.pk])
        fields = {
            'name': self.artist.name, 'age': 22, 'major': '디자인',
            'persona-TOTAL_FORMS': 0, 'persona-INITIAL_FORMS': 0,
            'routines-TOTAL_FORMS': 0, 'routines-INITIAL_FORMS': 0,
            'profile_photos-TOTAL_FORMS': 0, 'profile_photos-INITIAL_FORMS': 0,
        }
        upload = SimpleUploadedFile('portrait.webp', face, content_type='image/webp')
        self.assertEqual(editor.post(admin, {**fields, 'profile_image': upload}).status_code, 302)
        self.assertEqual(editor.post(admin, {**fields, 'status_message': '작업실'}).status_code, 302)
        new, old = self.client.get(history).json()['photos']
        self.assertTrue(new['current'])
        self.assertIsNotNone(new['changed_at'])
        self.assertEqual(old, {**current, 'current': False})
        self.assertEqual(b''.join(self.client.get(new['url']).streaming_content), face)
        self.assertEqual(editor.post(admin, {**fields, 'profile_image-clear': 'on'}).status_code, 302)
        restored, uploaded, baseline = self.client.get(history).json()['photos']
        self.assertTrue(restored['current'])
        self.assertEqual(uploaded, {**new, 'current': False})
        self.assertEqual(baseline, old)
        self.assertEqual(b''.join(self.client.get(uploaded['url']).streaming_content), face)

        manual_date = timezone.localdate() - timedelta(days=30)
        manual = SimpleUploadedFile('manual.webp', face, content_type='image/webp')
        self.assertEqual(editor.post(admin, {
            **fields, 'profile_photos-TOTAL_FORMS': 1,
            'profile_photos-0-image': manual, 'profile_photos-0-set_at_0': manual_date.isoformat(),
            'profile_photos-0-set_at_1': '12:00:00',
        }).status_code, 302)
        manual_photo = self.artist.profile_photos.get(image='characters/profile/manual.webp')
        self.assertEqual(timezone.localdate(manual_photo.set_at), manual_date)
        self.assertFalse(manual_photo.ai_generated)
        self.assertEqual(b''.join(self.client.get(
            reverse('character-profile-photo', args=[self.artist.pk, manual_photo.pk])
        ).streaming_content), face)

        self.room.delete()
        for url in [history, old['url'], new['url']]:
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(Client().get(url).status_code, 401)
            shown = self.other.get(url)
            self.assertIn('no-store', shown['Cache-Control'])
            # Read images to the end: an unread one keeps its file open, and Windows then cannot delete it.
            self.assertTrue(b''.join(shown))

    def test_empty_character_has_no_history_and_cannot_borrow_another_characters_image(self):
        friend = Character.objects.create(name='민준', age=23)
        Friendship.objects.create(user=self.a, character=friend)
        self.assertEqual(self.client.get(reverse('character-profile-images', args=[friend.pk])).json(), {'photos': []})
        artist_photo = self.artist.profile_photos.get()
        url = reverse('character-profile-photo', args=[friend.pk, artist_photo.pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_background_tracks_current_admin_file_and_friend_access(self):
        url = reverse('character-background', args=[self.artist.pk])
        self.assertIsNone(self.client.get(self.profile).json()['background_image'])
        self.assertEqual(self.client.get(url).status_code, 404)
        background = (settings.BASE_DIR / 'frontend/src/design/assets/studio-print.webp').read_bytes()
        self.artist.background_image.save('studio.webp', SimpleUploadedFile('studio.webp', background))
        self.assertEqual(self.client.get(self.profile).json()['background_image'], url)
        response = self.client.get(url)
        self.assertEqual(b''.join(response.streaming_content), background)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(self.artist.profile_photos.count(), 1)
        self.room.delete()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(Client().get(url).status_code, 401)
        self.artist.background_image = ''
        self.artist.save()
        self.assertEqual(self.other.get(url).status_code, 404)


class PortraitBaselineMigrationTests(TestCase):
    def test_existing_upload_and_shipped_portrait_without_inventing_history_or_dates(self):
        # bulk_create bypasses the current model's save hook, as in the pre-migration database.
        custom, shipped, blank, preserved = Character.objects.bulk_create([
            Character(name='도현', age=23, profile_image='characters/profile/actual.jpg'),
            Character(name='서윤', age=22), Character(name='민준', age=23),
            Character(name='수현', age=23, profile_image='characters/profile/current.jpg'),
        ])
        stamp = timezone.now()
        existing = ProfilePhoto.objects.create(character=preserved, image=preserved.profile_image.name,
                                               set_at=stamp, ai_generated=False)
        migration = import_module('world.migrations.0008_profile_photos_and_feed_likes')
        migration.record_baselines(apps, connection.schema_editor())
        migration.record_baselines(apps, connection.schema_editor())
        self.assertEqual(list(custom.profile_photos.values_list('image', 'bundled_portrait', 'set_at')),
                         [('characters/profile/actual.jpg', '', None)])
        self.assertEqual(list(shipped.profile_photos.values_list('image', 'bundled_portrait', 'set_at')),
                         [('', '서윤', None)])
        self.assertFalse(blank.profile_photos.exists())
        self.assertEqual(list(preserved.profile_photos.values_list('id', 'set_at', 'ai_generated')),
                         [(existing.pk, stamp, False)])
        custom.save()
        shipped.save()
        self.assertEqual(ProfilePhoto.objects.count(), 3)
