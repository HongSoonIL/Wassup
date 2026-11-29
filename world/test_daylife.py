from datetime import UTC, datetime, time, timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from world.clock import KST, routine_at
from world.daylife import approve_day, ensure_day, ensure_due_days, save_day
from world.models import Character, CharacterDay, FeedPost, PublicationWeek, State


NOW = datetime(2027, 4, 22, 12, tzinfo=KST)


class DayLifeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_world', stdout=StringIO())
        cls.character = Character.objects.get(name='도현')
        cls.editor = get_user_model().objects.create_user('legit-editor')

    def test_korean_cutoff_and_idempotent_catch_up(self):
        cutoff = NOW.replace(hour=3)
        ensure_due_days(cutoff - timedelta(seconds=1))
        self.assertEqual(set(CharacterDay.objects.values_list('day', flat=True)), {NOW.date()})
        original = self.character.days.get(day=NOW.date())
        ensure_due_days(cutoff)
        ensure_due_days(cutoff + timedelta(hours=12))
        self.assertEqual(CharacterDay.objects.count(), 4)
        self.assertFalse(CharacterDay.objects.exclude(published__isnull=True).exists())
        self.assertEqual(ensure_day(self.character, NOW.date()).pk, original.pk)
        self.assertNotEqual(original.draft['diary'], self.character.days.get(day=NOW.date() + timedelta(days=1)).draft['diary'])

    def test_edits_leave_published_slots_until_next_approval(self):
        slot = {'start': '11:00', 'end': '24:00', 'activity': '카페 제빙기 청소', 'state': State.FOCUS}
        original = ensure_day(self.character, NOW.date())
        original_draft = original.draft
        saved = save_day(original.pk, original.revision, diary='제빙기를 닦았어.', slots=[slot], user=self.editor)
        for write in (
            lambda: save_day(original.pk, original.revision, **original_draft, user=self.editor),
            lambda: approve_day(original.pk, original.revision, user=self.editor),
        ):
            with self.assertRaisesMessage(ValidationError, '일상이 변경됐어요'):
                write()
        with patch('world.daylife.world_now', return_value=NOW):
            approved = approve_day(saved.pk, saved.revision, user=self.editor)
            self.assertEqual(approved.published['slots'][0]['end'], '00:00')
            self.assertEqual(routine_at(self.character, NOW).activity, slot['activity'])
            updated = save_day(approved.pk, approved.revision, diary='정정했어.', slots=[], user=self.editor)
            self.assertEqual(updated.published_revision, approved.published_revision)
            self.assertEqual(routine_at(self.character, NOW).activity, slot['activity'])
            approved_again = approve_day(updated.pk, updated.revision, user=self.editor)
        self.assertEqual(approved_again.revision, 5)
        self.assertIsNone(routine_at(self.character, NOW))  # An approved gap replaces the weekday.

    def test_invalid_slots_and_blank_approval_leave_existing_revision(self):
        record = ensure_day(self.character, NOW.date())
        slot = {'start': '11:00', 'end': '12:30', 'activity': '정리', 'state': State.FOCUS}
        for slots in (
            [slot, {**slot, 'start': '12:00', 'end': '13:00'}],
            [{**slot, 'state': 'busy'}], [{**slot, 'end': '10:59'}], [{**slot, 'start': '24:00'}],
            [{**slot, 'activity': 'invalid\x00'}],
        ):
            with self.subTest(slots=slots), self.assertRaises(ValidationError):
                save_day(record.pk, record.revision, diary='정리했어.', slots=slots, user=self.editor)
        record.refresh_from_db()
        self.assertEqual(record.revision, 1)
        saved = save_day(record.pk, record.revision, diary=' ', slots=[slot], user=self.editor)
        with self.assertRaises(ValidationError):
            approve_day(saved.pk, saved.revision, user=self.editor)
        saved.refresh_from_db()
        self.assertIsNone(saved.published)
        self.assertEqual(saved.revision, 2)

    def test_draft_uses_character_routine_and_already_published_shared_facts(self):
        yesterday = NOW - timedelta(days=1)
        prior = ensure_day(self.character, yesterday.date())
        prior = save_day(prior.pk, prior.revision, diary='컵 손잡이가 헐거워서 따로 빼뒀어.', slots=[], user=self.editor)
        with patch('world.daylife.world_now', return_value=yesterday):
            prior = approve_day(prior.pk, prior.revision, user=self.editor)
        save_day(prior.pk, prior.revision, diary='초안에만 있는 비밀', slots=[], user=self.editor)
        week = PublicationWeek.objects.create(start=yesterday.date())
        for state, event_at, fact in [
            (FeedPost.State.PUBLISHED, yesterday, '텀블러 뚜껑을 바꿨다.'),
            (FeedPost.State.DRAFT, yesterday, '비공개 사진'),
            (FeedPost.State.SCHEDULED, NOW, '예약된 사진'),
            (FeedPost.State.PUBLISHED, NOW + timedelta(hours=3), '아직 일어나지 않은 일'),
        ]:
            FeedPost.objects.create(week=week, character=self.character, state=state, event_at=event_at,
                                    published_at=yesterday, publish_at=yesterday, public_facts=[fact])
        with patch('world.daylife.world_now', return_value=NOW):
            draft = ensure_day(self.character, NOW.date()).draft
        self.assertIn('컵 손잡이', draft['diary'])
        self.assertIn('텀블러 뚜껑', draft['diary'])
        for hidden in ('초안에만', '비공개', '예약된', '일어나지 않은'):
            self.assertNotIn(hidden, draft['diary'])
        self.assertTrue(any(slot['state'] == State.FOCUS and '카페' in slot['activity'] for slot in draft['slots']))
        self.assertRegex(draft['diary'].split('\n\n', 1)[0], '마감|알바')

    def test_active_routine_uses_korean_day_even_with_utc_input(self):
        self.character.routines.create(weekday=NOW.weekday(), start_time=time(11), end_time=time(13),
                                       activity='학과 도서관', state=State.FOCUS)
        self.assertEqual(routine_at(self.character, NOW.replace(minute=59, hour=11).astimezone(UTC)).activity, '학과 도서관')
