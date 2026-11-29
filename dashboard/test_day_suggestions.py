from datetime import date, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from dashboard.day_suggestions import KST, editorial_context, suggest, suggest_next_day
from llm.day_draft import propose_day
from world.daylife import approve_day, ensure_day, save_day
from world.models import Character


class DaySuggestionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.publisher = get_user_model().objects.create_user('publisher')
        cls.publisher.user_permissions.add(Permission.objects.get(codename='publish_week'))
        cls.reader = get_user_model().objects.create_user('reader')
        cls.person = Character.objects.create(name='도현', age=23, major='경영')
        cls.now = datetime(2026, 11, 3, 4, 15, tzinfo=KST)
        cls.record = ensure_day(cls.person, cls.now.date())
        cls.proposal = {'diary': '낡은 우산 손잡이를 고쳤어.', 'slots': []}

    @patch('dashboard.day_suggestions.propose_day')
    def test_only_operator_can_request_and_approve_is_separate(self, propose):
        propose.return_value = self.proposal
        url = reverse('studio-day-suggest', args=[self.record.pk])
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(url, {'revision': self.record.revision}).status_code, 403)
        self.client.force_login(self.publisher)
        self.assertEqual(self.client.get(url).status_code, 405)
        for _ in range(2):
            self.assertEqual(self.client.post(url, {'revision': self.record.revision}).status_code, 302)
        propose.assert_called_once()
        self.record.refresh_from_db()
        self.assertEqual(self.record.draft, self.proposal)
        self.assertIsNone(self.record.published)

    @patch('dashboard.day_suggestions.propose_day')
    def test_inflight_inference_does_not_overwrite_editor(self, propose):
        def concurrent_edit(context):
            save_day(self.record.pk, self.record.revision, diary='직접 쓴 일기', slots=[], user=self.publisher)
            return self.proposal
        propose.side_effect = concurrent_edit
        with self.assertRaises(ValidationError):
            suggest(self.record, self.record.revision, user=self.publisher, now=self.now)
        self.record.refresh_from_db()
        self.assertEqual(self.record.draft['diary'], '직접 쓴 일기')
        self.assertIsNone(self.record.suggestion_token)

    @override_settings(LLM_BACKEND='openai')
    @patch('dashboard.day_suggestions.propose_day')
    def test_worker_leaves_failed_draft_and_can_retry_by_hand(self, propose):
        propose.side_effect = ValidationError('unavailable')
        suggest_next_day(self.now.replace(hour=2))
        propose.assert_not_called()
        suggest_next_day(self.now)
        suggest_next_day(self.now + timedelta(minutes=1))
        propose.assert_called_once()
        self.record.refresh_from_db()
        self.assertIsNone(self.record.published)
        self.assertIsNone(self.record.suggestion_token)
        propose.side_effect = None
        propose.return_value = self.proposal
        saved = suggest(self.record, self.record.revision, user=self.publisher, now=self.now + timedelta(minutes=2))
        self.assertEqual(saved.draft, self.proposal)

    @patch('dashboard.day_suggestions.propose_day')
    def test_duplicate_claim_is_rejected_and_abandoned_claim_is_recoverable(self, propose):
        self.record.suggestion_token, self.record.suggestion_claimed_at = uuid4(), self.now
        self.record.save(update_fields=['suggestion_token', 'suggestion_claimed_at'])
        with self.assertRaises(ValidationError):
            suggest(self.record, self.record.revision, user=self.publisher, now=self.now)
        propose.assert_not_called()
        propose.return_value = self.proposal
        suggest(self.record, self.record.revision, user=self.publisher, now=self.now + timedelta(minutes=3))
        propose.assert_called_once()

    def test_previous_context_uses_last_approved_edition(self):
        prior = ensure_day(self.person, date(2026, 11, 2))
        prior = save_day(prior.pk, prior.revision, diary='승인된 우산 이야기', slots=[], user=self.publisher)
        prior = approve_day(prior.pk, prior.revision, user=self.publisher)
        save_day(prior.pk, prior.revision, diary='미승인 수정', slots=[], user=self.publisher)
        self.assertEqual(editorial_context(self.record)['previous_days'],
                         [{'date': '2026-11-02', 'diary': '승인된 우산 이야기'}])

    @override_settings(LLM_BACKEND='openai')
    @patch('llm.day_draft.request_object')
    def test_model_cannot_rewrite_fixed_appointments(self, request):
        request.return_value = {'diary': '커피를 마셨어.', 'change': {'index': 0, 'activity': '카페', 'state': 'free'}}
        context = {'slots': [{'start': '09:00', 'end': '10:00', 'activity': '수업', 'state': 'class'}],
                   'eligible_indexes': []}
        with self.assertRaises(ValidationError):
            propose_day(context)
