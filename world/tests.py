from datetime import time
from importlib import import_module
from io import StringIO

from django.apps import apps
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection
from django.test import TestCase

from .models import Character, Persona, RoutineTemplate, State


class SeedWorldTests(TestCase):
    def test_seed_is_idempotent(self):
        call_command('seed_world', stdout=StringIO())
        call_command('seed_world', stdout=StringIO())

        self.assertEqual(Character.objects.count(), 2)
        self.assertEqual(Persona.objects.count(), 2)
        for character in Character.objects.all():
            self.assertEqual(character.routines.order_by().values('weekday').distinct().count(), 7)
        dohyun = Character.objects.get(name='도현')
        self.assertEqual(dohyun.persona.ignore_percent, 15)
        self.assertEqual(dohyun.routines.filter(weekday=RoutineTemplate.Weekday.THU).count(), 11)
        self.assertTrue(
            dohyun.routines.filter(activity='카페 알바', start_time=time(18), end_time=time(22), state=State.FOCUS).exists()
        )

    def test_edited_weekday_survives_reseeding(self):
        call_command('seed_world', stdout=StringIO())
        artist = Character.objects.get(name='서윤')
        studio = artist.routines.get(weekday=1, start_time=time(14))
        studio.activity = '전시 설치'
        studio.save(update_fields=['activity'])
        call_command('seed_world', stdout=StringIO())
        studio.refresh_from_db()
        self.assertEqual(studio.activity, '전시 설치')

    def test_weekend_upgrade_matches_fresh_seed_and_skips_edited_days(self):
        call_command('seed_world', stdout=StringIO())
        weekends = RoutineTemplate.objects.filter(weekday__in=(5, 6))
        dohyun, seoyun = (Character.objects.get(name=name) for name in ('도현', '서윤'))
        untouched = weekends.exclude(character=dohyun, weekday=6).exclude(character=seoyun, weekday=5)
        fields = ('character_id', 'weekday', 'start_time', 'end_time', 'activity', 'state')
        fresh = list(untouched.order_by(*fields).values_list(*fields))

        weekends.filter(state=State.FREE).delete()  # Original seed had only the sleep row.
        dohyun.routines.create(weekday=6, start_time=time(12), end_time=time(16), activity='카페 알바', state=State.FOCUS)
        seoyun.routines.filter(weekday=5).update(end_time=time(10))  # Edited sleep-only day.
        custom = weekends.exclude(pk__in=untouched.values('pk')).order_by('pk')
        before = list(custom.values_list('pk', *fields))

        upgrade = import_module('world.migrations.0010_weekend_free_slots').add_weekend_free_slots
        for _ in range(2):
            upgrade(apps, connection.schema_editor())
        self.assertEqual(list(untouched.order_by(*fields).values_list(*fields)), fresh)
        self.assertEqual(list(custom.values_list('pk', *fields)), before)


class RoutineTemplateRuleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.character = Character.objects.create(name='도현', age=23, major='경영학과 3학년')

    def routine(self, start, end):
        return RoutineTemplate(
            character=self.character, weekday=RoutineTemplate.Weekday.THU,
            start_time=start, end_time=end, activity='집', state=State.FREE,
        )

    def test_midnight_end_is_allowed(self):
        r = self.routine(time(22, 30), time(0, 0))
        r.full_clean()
        r.save()

    def test_end_before_start_is_rejected(self):
        r = self.routine(time(22, 30), time(1, 30))
        with self.assertRaises(ValidationError):
            r.full_clean()
        with self.assertRaises(IntegrityError):
            r.save()


class PersonaRuleTests(TestCase):
    def test_bubble_max_below_min_is_rejected(self):
        character = Character.objects.create(name='서윤', age=22, major='시각디자인과 3학년')
        persona = Persona(character=character, personality='공감파', speech_rules='길게', bubble_min=3, bubble_max=2)
        with self.assertRaises(ValidationError):
            persona.full_clean()
        with self.assertRaises(IntegrityError):
            persona.save()
