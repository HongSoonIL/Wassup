from django.core.management.base import BaseCommand, CommandError

from accounts.models import WithdrawnPhoto
from accounts.withdrawal import purge_withdrawn_photos


class Command(BaseCommand):
    help = 'Retry pending private photo deletions for withdrawn accounts.'

    def handle(self, *args, **options):
        failures = purge_withdrawn_photos(WithdrawnPhoto.objects.all())
        if failures:
            raise CommandError(f'{failures} photo deletions still need a retry.')
