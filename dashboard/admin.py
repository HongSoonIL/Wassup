from django.contrib import admin

from world.models import Character, Persona, RoutineTemplate


def character_admin_links(request):
    if not admin.site.has_permission(request):
        return []
    links = []
    for app in admin.site.get_app_list(request, app_label='world'):
        for model in app['models']:
            if model['model'] in (Character, Persona, RoutineTemplate):
                if model['admin_url']:
                    links.append({'label': model['name'], 'url': model['admin_url']})
                elif model['add_url']:
                    links.append({'label': model['name'] + ' 추가', 'url': model['add_url']})
    return links
