from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from chat.models import Friendship
from world.models import Character


@override_settings(DEBUG=False)
class NotFoundPageTests(TestCase):
    def check_page(self, path, heading, destination):
        response = self.client.get(path)
        self.assertContains(response, f'<h1>{heading}</h1>', status_code=404, html=True)
        self.assertContains(response, f'href="{reverse(destination)}"', status_code=404)
        self.assertEqual(self.client.get(reverse(destination)).status_code, 200)

    def test_unknown_address_before_and_after_login(self):
        path = '/missing-page/'
        self.check_page(path, '페이지를<br>찾을 수 없어요', 'login')
        self.client.force_login(User.objects.create_user('reader'))
        self.check_page(path, '페이지를<br>찾을 수 없어요', 'feed')

    def test_old_chat_link_returns_to_messages(self):
        user = User.objects.create_user('reader')
        self.client.force_login(user)
        friend = Character.objects.create(name='도현', age=23)
        room = Friendship.objects.create(user=user, character=friend)
        path = reverse('chat-page', args=[room.pk])
        room.delete()
        self.check_page(path, '대화방을<br>찾을 수 없어요', 'messages')

    def test_another_members_room_looks_like_a_missing_room(self):
        owner = User.objects.create_user('owner')
        friend = Character.objects.create(name='도현', age=23)
        room = Friendship.objects.create(user=owner, character=friend)
        self.client.force_login(User.objects.create_user('reader'))
        path = reverse('chat-page', args=[room.pk])
        self.check_page(path, '대화방을<br>찾을 수 없어요', 'messages')
        self.assertNotContains(self.client.get(path), '내 채팅방이 아니에요', status_code=404)
