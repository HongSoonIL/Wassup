from datetime import time

from django.db import migrations


def add_weekend_free_slots(apps, schema_editor):
    Character = apps.get_model('world', 'Character')
    Routine = apps.get_model('world', 'RoutineTemplate')
    db = schema_editor.connection.alias
    # Freeze the old seed signature here. Never fill gaps in a customised or approved day.
    for name, wake in [('도현', time(9, 30)), ('서윤', time(8))]:
        for character_id in Character.objects.using(db).filter(name=name).values_list('pk', flat=True):
            for weekday in (5, 6):
                rows = Routine.objects.using(db).filter(character_id=character_id, weekday=weekday)
                if list(rows.values_list('start_time', 'end_time', 'activity', 'state')) != [
                    (time(0), wake, '자는 중', 'sleep'),
                ]:
                    continue
                rows.bulk_create([
                    Routine(character_id=character_id, weekday=weekday, start_time=start, end_time=end,
                            activity=activity, state='free')
                    for start, end, activity in [(time(12), time(14), '점심시간'), (time(18), time(20), '집에서 쉬는 중')]
                ])


class Migration(migrations.Migration):
    dependencies = [('world', '0009_character_days')]
    # Once inserted these are operator-editable rows, not safe to delete on reversal.
    operations = [migrations.RunPython(add_weekend_free_slots, migrations.RunPython.noop)]
