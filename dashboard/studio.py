from datetime import date, timedelta
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.urls import reverse


STUDIO_PAGES = {
    'studio': '주간 발행',
    'studio-days': '캐릭터 일상',
    'studio-readiness': '운영 현황',
    'studio-rules': '대화 규칙',
}


def publisher_page(view):
    # A studio address is opened in a browser, so a member gets the 403 page instead of the JSON the API answers with.
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.has_perm('world.publish_week'):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


def parse_week_start(value):
    try:
        start = date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if value == start.isoformat() and start.weekday() == 0 and start <= date.max - timedelta(days=7):
        return start
    return None


def render_studio(request, template, context, *, status=200):
    route = request.resolver_match.url_name
    can_publish = request.user.has_perm('world.publish_week')
    start = context.get('studio_week') or parse_week_start(request.GET.get('week_start'))
    query = {'week_start': start.isoformat()} if can_publish and start else None
    links = [
        {
            'label': label,
            'url': (context.get('day_url') if name == route == 'studio-days' else None)
            or reverse(name, query=query),
            'active': name == route,
        }
        for name, label in STUDIO_PAGES.items()
        if can_publish or name == 'studio-rules'
    ]
    return render(request, template, {
        **context,
        'studio_title': STUDIO_PAGES[route],
        'studio_landing': links[0]['url'],
        'studio_links': links,
        'studio_url': next(link['url'] for link in links if link['active']),
    }, status=status)
