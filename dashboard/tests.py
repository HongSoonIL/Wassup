from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from world.models import PublicationWeek


class StudioAccessTests(TestCase):
    def test_staff_tools_offer_a_return_to_a_permitted_studio_page(self):
        staff = get_user_model().objects.create_user('character-editor', is_staff=True)
        self.client.force_login(staff)
        index = reverse('admin:index')
        self.assertNotContains(self.client.get(index), '운영 스튜디오')
        for permission, route in (('change_dialoguerules', 'studio-rules'), ('publish_week', 'studio')):
            with self.subTest(permission=permission):
                staff.user_permissions.add(Permission.objects.get(codename=permission))
                self.assertContains(self.client.get(index), f'href="{reverse(route)}">운영 스튜디오</a>')

    def test_studio_and_direct_operator_endpoints_require_publish_permission(self):
        week = PublicationWeek.objects.create(start=date(2026, 11, 23))
        detail = f'/api/ops/weeks/{week.pk}/'
        self.assertRedirects(self.client.get('/studio/'), '/login/?next=/studio/')
        self.assertEqual(self.client.get(detail).status_code, 401)

        user = get_user_model().objects.create_user('reader')
        self.client.force_login(user)
        for url in ('/studio/', '/studio/days/', '/studio/readiness/', '/studio/rules/'):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, '스튜디오는 운영자가 쓰는 화면이에요.', status_code=403)
                self.assertContains(page, 'href="/feed/"', status_code=403)
                self.assertIn('text/html', page['Content-Type'])
        denied = self.client.post('/studio/days/', {'action': 'create'})
        self.assertContains(denied, '스튜디오는 운영자가 쓰는 화면이에요.', status_code=403)
        self.assertEqual(self.client.get('/api/admin/rules/').json(), {'detail': '대화 규칙을 볼 권한이 필요해요.'})
        for url in (detail, '/api/ops/photos/example/'):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        for url in ('/api/ops/weeks/generate/', f'{detail}approve/'):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url, {}, content_type='application/json').status_code, 403)

        operator = get_user_model().objects.create_user('publisher')
        operator.user_permissions.add(Permission.objects.get(
            content_type__app_label='world', codename='publish_week',
        ))
        self.client.force_login(operator)
        self.assertContains(self.client.get('/studio/'), '<title>주간 발행 · wassup</title>')
        self.assertEqual(self.client.get(detail).json()['id'], week.pk)
        self.assertContains(self.client.get('/feed/'), '<title>피드 · wassup</title>')
        for url in ('/feed/', '/home/', '/messages/', '/discover/'):
            with self.subTest(url=url):
                response = self.client.get(url, follow=True)
                self.assertNotContains(response, 'data-can-publish')
                self.assertNotContains(response, '스튜디오 메뉴')
                self.assertNotContains(response, 'studio-header')

    def test_publisher_gets_the_shared_shell_and_selected_week_on_each_route(self):
        operator = get_user_model().objects.create_user('publisher')
        operator.user_permissions.add(Permission.objects.get(codename='publish_week'))
        self.client.force_login(operator)
        week = {'week_start': '2027-04-19'}
        for route, title in (
            ('studio', '주간 발행'), ('studio-days', '캐릭터 일상'),
            ('studio-readiness', '운영 현황'), ('studio-rules', '대화 규칙'),
        ):
            with self.subTest(route=route):
                response = self.client.get(reverse(route, query=week))
                self.assertContains(response, 'class="studio-header"', count=1)
                self.assertContains(response, 'id="studio-main"', count=1)
                self.assertContains(response, '<span>스튜디오</span>', count=1)
                self.assertContains(response, f'<title>{title} · wassup</title>')
                self.assertContains(response, f'<h1>{title}</h1>', count=1)
                self.assertContains(response, f'aria-current="page">{title}</a>', count=1)
                self.assertContains(response, f'class="studio-brand" href="{reverse("studio", query=week)}"')
                self.assertEqual(len(response.context['studio_links']), 4)
