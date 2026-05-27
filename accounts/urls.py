from django.urls import path, include
from rest_framework import routers
from rest_framework_simplejwt.views import TokenRefreshView

from . import views

router = routers.DefaultRouter()
router.register(r'users', views.UserViewSet, basename='user')

urlpatterns = [
    # Auth
    path('auth/signup/',  views.SignupView.as_view(),      name='auth-signup'),
    path('auth/signin/',  views.SigninView.as_view(),      name='auth-signin'),
    path('auth/refresh/', TokenRefreshView.as_view(),      name='auth-refresh'),
    path('auth/logout/',  views.LogoutView.as_view(),      name='auth-logout'),
    path('auth/me/',       views.CurrentUserView.as_view(), name='auth-me'),
    path('auth/my-stats/', views.MyStatsView.as_view(),     name='auth-my-stats'),

    # Admin: users
    path('', include(router.urls)),
]
