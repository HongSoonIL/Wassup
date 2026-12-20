from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse

from world.models import Character, CharacterDay, RoutineTemplate, State


class StudioDayTests(TestCase):
    day = date(2027, 4, 20)

    @classmethod
    def setUpTestData(cls):
        cls.character = Character.objects.create(name='수민', age=22, major='디자인')
        cls.other = Character.objects.create(name='지우', age=24, major='수학')
        cls.operator = get_user_model().objects.create_user('day-operator')
        cls.operator.user_permissions.add(Permission.objects.get(
            content_type__app_label='world', codename='publish_week',
        ))
        RoutineTemplate.objects.create(
            character=cls.character, weekday=cls.day.weekday(), start_time=time(18),
            end_time=time(0), activity='작업실에서 인쇄', state=State.FOCUS,
        )

    def setUp(self):
        self.enterContext(patch('dashboard.day_views.world_now', return_value=datetime(2027, 4, 19, 16, tzinfo=UTC)))
        self.days = reverse('studio-days')
        self.selected = reverse('studio-days', query={'character': self.character.pk, 'date': self.day.isoformat()})
        self.client.force_login(self.operator)

    def create_draft(self):
        self.assertRedirects(self.client.post(self.selected, {'action': 'create'}), self.selected)
        return CharacterDay.objects.get(character=self.character, day=self.day)

    def edit(self, record, diary='작업실에서 두 가지 색을 인쇄했다.', **fields):
        return self.client.post(self.selected, {
            'action': 'save', 'revision': record.revision, 'diary': diary,
            'slot_start': '18:00', 'slot_end': '24:00', 'slot_activity': '포스터 인쇄', 'slot_state': State.FOCUS,
            **fields,
        })

    def test_page_and_actions_use_the_studio_permission_and_csrf(self):
        self.client.logout()
        self.assertRedirects(self.client.get(self.days), '/login/?next=' + self.days)
        staff = get_user_model().objects.create_user('staff-without-publish', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(self.selected).status_code, 403)
        self.assertEqual(self.client.post(self.selected, {'action': 'create'}).status_code, 403)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.operator)
        csrf.get(self.selected)
        self.assertEqual(csrf.post(self.selected, {'action': 'create'}).status_code, 403)
        token = csrf.cookies['csrftoken'].value
        self.assertRedirects(csrf.post(self.selected, {'action': 'create', 'csrfmiddlewaretoken': token}), self.selected)

    def test_korean_date_navigation_is_bounded_and_get_never_creates_drafts(self):
        response = self.client.get(self.days)
        self.assertContains(response, 'value="2027-04-20"')
        self.assertContains(response, '/studio/?week_start=2027-04-19')
        self.assertContains(response, 'date=2027-04-21')
        self.assertContains(response, '새 초안 만들기')
        self.assertIn('no-store', response['Cache-Control'])
        next_day = self.day + timedelta(days=1)
        response = self.client.get(self.days, {'date': next_day.isoformat(), 'character': self.other.pk})
        self.assertEqual(response.context['character'], self.other)
        self.assertEqual(response.context['day'], next_day)
        for fields in ({'date': '20270420'}, {'date': '9999-12-31'}, {'character': '0'}):
            with self.subTest(fields=fields):
                invalid = reverse('studio-days', query=fields)
                self.assertEqual(self.client.get(invalid).status_code, 400)
                self.assertEqual(self.client.post(invalid, {'action': 'create'}).status_code, 400)
        self.assertFalse(CharacterDay.objects.exists())

    def test_weekly_readiness_and_rules_navigation_is_staff_only(self):
        week = {'week_start': '2027-04-19'}
        self.assertContains(self.client.get(reverse('studio', query=week)),
                            f'href="{reverse("studio-days", query=week)}">캐릭터 일상</a>')
        for name in ('studio-readiness', 'studio-rules'):
            self.assertContains(self.client.get(reverse(name)), f'href="{self.days}">캐릭터 일상</a>')
            self.assertContains(self.client.get(self.days), f'href="{reverse(name, query=week)}"')
        self.assertNotContains(self.client.get(reverse('feed')), '스튜디오 메뉴')

    def test_studio_week_links_open_a_day_and_preserve_historical_weeks(self):
        for start, shown_day in (('2027-04-19', '2027-04-19'), ('2025-01-06', '2027-04-20')):
            with self.subTest(start=start):
                response = self.client.get(self.days, {'week_start': start})
                self.assertContains(response, f'value="{shown_day}"')
                self.assertContains(response, f'/studio/?week_start={start}')
                self.assertContains(response, 'aria-current="page">캐릭터 일상</a>')

    def test_draft_is_saved_approved_separately_and_can_be_restored(self):
        record = self.create_draft()
        self.assertRedirects(self.client.post(self.selected, {'action': 'create'}), self.selected)
        self.assertEqual(CharacterDay.objects.count(), 1)
        self.assertContains(self.client.get(self.selected), 'value="24:00"')
        self.assertContains(self.client.get(self.selected), 'AI 하루 제안')
        self.assertContains(self.client.get(self.selected), f'action="{reverse("studio-day-suggest", args=[record.pk])}"')
        response = self.edit(record)
        self.assertRedirects(response, self.selected)
        record.refresh_from_db()
        self.assertIsNone(record.published)
        self.assertEqual(record.draft['slots'][0]['end'], '00:00')
        self.assertFalse(record.published_slots.exists())
        self.assertRedirects(self.client.post(self.selected, {
            'action': 'approve', 'revision': record.revision, 'diary': '저장하지 않은 글',
        }), self.selected)
        record.refresh_from_db()
        published = record.published
        self.assertEqual(published, record.draft)
        self.assertEqual(published['diary'], '작업실에서 두 가지 색을 인쇄했다.')
        self.assertEqual(record.published_slots.get().end_time, time(0))
        self.assertRedirects(self.edit(record, diary='수정 중인 일기'), self.selected)
        record.refresh_from_db()
        self.assertEqual(record.published, published)
        review = self.client.get(self.selected)
        self.assertContains(review, '수정 중인 일기')
        self.assertContains(review, published['diary'])
        self.assertRedirects(self.client.post(self.selected, {'action': 'restore', 'revision': record.revision}), self.selected)
        record.refresh_from_db()
        self.assertEqual(record.draft, published)
        self.assertEqual(record.published, published)

    def test_blank_diary_can_be_saved_but_cannot_be_approved(self):
        record = self.create_draft()
        self.assertRedirects(self.edit(record, diary=' '), self.selected)
        record.refresh_from_db()
        self.assertEqual(record.draft['diary'], '')
        response = self.client.post(self.selected, {'action': 'approve', 'revision': record.revision})
        self.assertContains(response, '일기를 작성', status_code=422)
        record.refresh_from_db()
        self.assertIsNone(record.published)

    def test_text_limits_count_characters_like_the_server(self):
        self.create_draft()
        page = self.client.get(self.selected)
        # Native maxlength counts an emoji as two, so the studio script enforces the limit instead.
        self.assertNotContains(page, 'name="diary" maxlength')
        self.assertContains(page, 'name="diary" data-max-chars="4000"')
        self.assertContains(page, 'data-max-chars="100"')
        self.assertContains(page, 'dashboard/text-limit.js')

    def test_form_line_breaks_count_as_one_character(self):
        record = self.create_draft()
        diary = '\n'.join(['가' * 1999, '나' * 2000])
        # Browsers send a line break in a form field as CRLF.
        self.assertRedirects(self.edit(record, diary=diary.replace('\n', '\r\n')), self.selected)
        record.refresh_from_db()
        self.assertEqual(record.draft['diary'], diary)
        too_long = self.edit(record, diary=diary.replace('\n', '\r\n') + '다')
        self.assertContains(too_long, '일기는 4,000자 이하의 올바른 글이어야 해요.', status_code=422)
        too_long = self.edit(record, slot_activity='가' * 101)
        self.assertContains(too_long, '활동은 100자 이하의 올바른 글이어야 해요.', status_code=422)

    def test_invalid_and_stale_forms_preserve_text_without_overwriting(self):
        record = self.create_draft()
        invalid = self.edit(record, diary='겹치는 초안', slot_start=['18:00', '19:00'],
                            slot_end=['24:00', '21:30'], slot_activity=['인쇄', '과제'], slot_state=['focus', 'focus'])
        self.assertContains(invalid, '겹치는 일과', status_code=422)
        self.assertContains(invalid, '겹치는 초안', status_code=422)
        self.assertEqual(CharacterDay.objects.get(pk=record.pk).revision, record.revision)
        self.assertRedirects(self.edit(record, diary='다른 창에서 저장한 일기'), self.selected)
        stale = self.edit(record, diary='아직 저장하지 않은 내 초안')
        self.assertContains(stale, '최신 초안 열기', status_code=409)
        self.assertContains(stale, '아직 저장하지 않은 내 초안', status_code=409)
        self.assertContains(stale, '다른 창에서 저장한 일기', status_code=409)
        self.assertEqual(self.client.post(self.selected, {'action': 'approve', 'revision': record.revision}).status_code, 409)
        record.refresh_from_db()
        self.assertEqual(record.draft['diary'], '다른 창에서 저장한 일기')
        self.assertIsNone(record.published)

    def test_slot_add_and_remove_without_javascript_do_not_save(self):
        record = self.create_draft()
        form = {'revision': record.revision, 'diary': '편집 중인 글', 'slot_start': '12:00',
                'slot_end': '13:00', 'slot_activity': '점심', 'slot_state': State.FREE}
        add = self.client.post(self.selected, {**form, 'action': 'add_slot'})
        self.assertContains(add, '편집 중인 글')
        self.assertEqual(len(add.context['draft']['slots']), 2)
        remove = self.client.post(self.selected, {**form, 'remove_slot': '0'})
        self.assertEqual(remove.context['draft']['slots'], [])
        current = CharacterDay.objects.get(pk=record.pk)
        self.assertEqual(current.revision, record.revision)
        self.assertEqual(current.draft, record.draft)
