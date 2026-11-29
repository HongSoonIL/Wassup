from django.contrib.auth.views import LogoutView
from django.urls import path

from . import post_views, settings_views, views

urlpatterns = [
    path('', views.entry, name='entry'),
    path('login/', views.SessionLoginView.as_view(), name='login'),
    path('login/recover/', settings_views.recover_password, name='recover-password'),
    path('logout/', LogoutView.as_view(next_page='/login/'), name='logout'),
    path('signup/', views.signup, name='signup'),
    path('home/', views.friends_page, {'page': 'home'}, name='home'),
    path('messages/', views.friends_page, {'page': 'messages'}, name='messages'),
    path('me/', views.my_profile, name='my-profile'),
    path('me/settings/password/', settings_views.change_password, name='change-password'),
    path('me/settings/recovery-code/', settings_views.issue_recovery_code, name='issue-recovery-code'),
    path('me/settings/usage-alert/', settings_views.set_usage_alert, name='set-usage-alert'),
    path('me/settings/withdraw/', settings_views.withdraw_account, name='withdraw-account'),
    path('api/me/preferences/', views.my_preferences, name='my-preferences'),
    path('api/me/posts/', post_views.my_posts, name='my-posts'),
    path('api/me/posts/<int:post_id>/', post_views.delete_post, name='my-post'),
    path('api/me/posts/<int:post_id>/photo/', post_views.post_photo, name='my-post-photo'),
    path('discover/', views.friends_page, {'page': 'discover'}, name='discover'),
    path('people/<int:character_id>/', views.friends_page, {'page': 'profile'}, name='friend-profile'),
]
