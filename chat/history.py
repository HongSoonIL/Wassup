"""Clear only the data associated with a locked friendship's conversation."""

from django.db import transaction
from django.db.models import F

from accounts.withdrawal import queue_message_photos
from memory.models import RoomMemoryState
from world.clock import world_now

from . import quota
from .live import publish_room_events
from .models import BirthdayGreeting, PersonalPostReaction, ProactiveDelivery


class HistoryChanged(Exception):
    def __init__(self, revision):
        self.revision = revision


def clear_locked_room(room):
    now = world_now()
    quota.current_usage(room.user_id, now).save()
    room.history_revision += 1
    room.history_cleared_at = now
    room.support_until = None
    room.save(update_fields=['history_revision', 'history_cleared_at', 'support_until'])

    # Invalidate open memory controls while keeping both consent switches.
    state, _ = RoomMemoryState.objects.get_or_create(room=room)
    RoomMemoryState.objects.filter(pk=state.pk).update(
        revision=F('revision') + 1, history_floor=0, result_history_floor=0,
    )
    # Personal posts survive. The terminal decision prevents an old post from
    # being reacted to again, while the description belonged to this dialogue.
    PersonalPostReaction.objects.filter(post__reaction_message__room=room).update(photo_description='')
    BirthdayGreeting.objects.filter(user_id=room.user_id, character_id=room.character_id, sent_at__isnull=True).delete()
    # Retain the account-wide cap without keeping a delivery linked to the room.
    ProactiveDelivery.objects.filter(room=room).update(room=None)
    revision = room.history_revision
    transaction.on_commit(
        lambda: publish_room_events(room.pk, [{'type': 'history.cleared'}], history_revision=revision, timeout=0.4),
        robust=True,
    )
    messages = room.messages.all()
    queue_message_photos(messages)
    messages.delete()  # Cascades replies, bubbles, memories, extraction jobs and schedule claims.
