from django.urls import path

from . import views
from .day_views import days_page
from .readiness import monitor, readiness_page
from .rules_views import rules_api, rules_page

urlpatterns = [
    path('studio/', views.studio_page, name='studio'),
    path('studio/days/', days_page, name='studio-days'),
    path('studio/rules/', rules_page, name='studio-rules'),
    path('feed/', views.feed_page, name='feed'),
    path('api/ops/weeks/generate/', views.generate),
    path('api/ops/weeks/<int:week_id>/', views.week_detail, name='studio-week-detail'),
    path('api/ops/weeks/<int:week_id>/approve/', views.approve_week),
    path('api/ops/weeks/<int:week_id>/posts/<int:post_id>/', views.patch_post),
    path('api/ops/weeks/<int:week_id>/posts/<int:post_id>/regenerate-photo/', views.regenerate_photo),
    path('api/ops/weeks/<int:week_id>/posts/<int:post_id>/retry/', views.retry_post),
    path('api/ops/photos/<slug:key>/', views.preview),
    path('api/admin/rules/', rules_api, name='admin-rules'),
    path('api/feed/', views.feed),
    path('api/feed/<int:post_id>/like/', views.post_like, name='feed-like'),
    path('api/characters/<int:character_id>/profile/', views.profile),
    path('api/characters/<int:character_id>/profile-images/', views.profile_images, name='character-profile-images'),
    path('api/characters/<int:character_id>/background/', views.profile_background, name='character-background'),
    path('api/characters/<int:character_id>/profile-images/<int:photo_id>/', views.profile_photo, name='character-profile-photo'),
    path('api/posts/<int:post_id>/photo/', views.photo),
    path('api/posts/<int:post_id>/previous/', views.previous_post),
    path('studio/readiness/', readiness_page, name='studio-readiness'),
    path('api/admin/monitor/', monitor, name='admin-monitor'),
]
