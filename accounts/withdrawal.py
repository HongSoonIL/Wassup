import logging

from django.db import transaction

from chat.models import Message

from .models import PersonalPost, WithdrawnPhoto
from .private_photos import user_photo_storage


logger = logging.getLogger(__name__)


def purge_withdrawn_photos(pending):
    failures = 0
    using = pending.db
    for pk in pending.values_list('pk', flat=True).iterator(chunk_size=200):
        with transaction.atomic(using=using):
            photo = pending.model.objects.using(using).select_for_update(skip_locked=True).filter(pk=pk).first()
            if not photo:
                continue
            # Normal uploads have random keys. Preserve a key still referenced by an older record.
            if not (PersonalPost.objects.using(using).filter(photo=photo.name).exists()
                    or Message.objects.using(using).filter(user_photo=photo.name).exists()):
                try:
                    user_photo_storage().delete(photo.name)
                except Exception:
                    logger.exception('Private photo deletion %s will be retried.', photo.pk)
                    failures += 1
                    continue
            photo.delete()
    return failures


def queue_private_photo_removal(names, using):
    # Upserting also locks a pre-existing key that another cleanup might have claimed.
    queue = WithdrawnPhoto.objects.using(using)
    queue.bulk_create([WithdrawnPhoto(name=name) for name in sorted(names)],
                      update_conflicts=True, unique_fields=['name'], update_fields=['name'])
    transaction.on_commit(lambda: purge_withdrawn_photos(queue.filter(name__in=names)), using=using, robust=True)


def queue_message_photos(messages):
    with_photos = messages.exclude(user_photo='')
    names = set(with_photos.values_list('user_photo', flat=True))
    if names:
        queue_private_photo_removal(names, messages.db)
        with_photos.update(user_photo='')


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
        queue_private_photo_removal(names, user._state.db)
        # Transfer the files in one batch before the cascade visits individual messages/posts.
        posts.update(photo='')
        messages.update(user_photo='')
    user.delete()
