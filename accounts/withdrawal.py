import logging

from django.db import transaction

from chat.models import Message

from .models import PersonalPost, WithdrawnPhoto
from .private_photos import user_photo_storage


logger = logging.getLogger(__name__)


def purge_withdrawn_photos(pending):
    failures = 0
    for pk in pending.values_list('pk', flat=True).iterator(chunk_size=200):
        with transaction.atomic():
            photo = WithdrawnPhoto.objects.select_for_update(skip_locked=True).filter(pk=pk).first()
            if not photo:
                continue
            # Normal uploads have random keys. Preserve a key still referenced by an older record.
            if not (PersonalPost.objects.filter(photo=photo.name).exists()
                    or Message.objects.filter(user_photo=photo.name).exists()):
                try:
                    user_photo_storage().delete(photo.name)
                except Exception:
                    logger.exception('Could not remove withdrawn photo %s; its deletion is queued.', photo.pk)
                    failures += 1
                    continue
            photo.delete()
    return failures


def delete_locked_account(user):
    """Caller holds the user row FOR UPDATE in the same transaction."""
    # Chat and reaction workers can already hold a room or post while waiting for the user.
    # NOWAIT lets the caller roll back instead of deadlocking or collecting a changing graph.
    list(user.personal_posts.select_for_update(nowait=True).values_list('pk', flat=True))
    list(user.friendships.select_for_update(nowait=True).values_list('pk', flat=True))
    posts = user.personal_posts.exclude(photo='')
    messages = Message.objects.filter(room__user=user).exclude(user_photo='')
    names = set(posts.values_list('photo', flat=True)) | set(messages.values_list('user_photo', flat=True))
    if names:
        # Lock existing keys as well. A concurrent purge may still see a live reference to a shared key.
        WithdrawnPhoto.objects.bulk_create(
            [WithdrawnPhoto(name=name) for name in sorted(names)], update_conflicts=True,
            unique_fields=['name'], update_fields=['name'],
        )
        # Transfer the keys before cascading. The ordinary single-record deletion hooks
        # would otherwise delete the same files without a durable retry on storage failure.
        posts.update(photo='')
        messages.update(user_photo='')
        transaction.on_commit(lambda: purge_withdrawn_photos(WithdrawnPhoto.objects.filter(name__in=names)), robust=True)
    user.delete()
