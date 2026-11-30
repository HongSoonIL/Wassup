from importlib import import_module

from channels.auth import get_user
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings

from .live import room_group
from .models import Friendship


class ChatConsumer(AsyncJsonWebsocketConsumer):
    group_name = None

    async def connect(self):
        user = self.scope['user']
        room_id = self.scope['url_route']['kwargs']['room_id']
        if not user.is_authenticated or not await self.user_owns_room(user.pk, room_id):
            await self.close()
            return
        group_name = room_group(room_id)
        await self.channel_layer.group_add(group_name, self.channel_name)
        self.group_name = group_name
        await self.accept()

    async def disconnect(self, close_code):
        if self.group_name:
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        # This socket only delivers server events. Chat writes use the authenticated REST API.
        return

    async def chat_events(self, message):
        # Channels caches the handshake session. Reload it before sending a batch so
        # logout, expiry, password reset and withdrawal also apply to open sockets.
        session = import_module(settings.SESSION_ENGINE).SessionStore(self.scope['session'].session_key)
        user = await get_user({'session': session})
        if not user.is_authenticated or user.pk != self.scope['user'].pk:
            await self.close(code=4401)
            return
        room_id = self.scope['url_route']['kwargs']['room_id']
        revision = message.get('history_revision', 0)
        current = await self.history_revision(user.pk, room_id)
        if current is None:
            await self.close(code=4404)
            return
        if revision != current:
            return
        for event in message['events']:
            await self.send_json({**event, 'history_revision': revision} if revision else event)

    @database_sync_to_async
    def user_owns_room(self, user_id, room_id):
        return Friendship.objects.filter(pk=room_id, user_id=user_id).exists()

    @database_sync_to_async
    def history_revision(self, user_id, room_id):
        return Friendship.objects.filter(pk=room_id, user_id=user_id).values_list('history_revision', flat=True).first()
