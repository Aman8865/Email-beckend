from django.contrib import admin
from django.urls import path, include
from rest_framework import routers
from campaigns.views import CampaignViewSet, EmailTemplateViewSet, EmailSenderViewSet
from campaigns.views_unsubscribe import UnsubscribeView

router = routers.DefaultRouter()
router.register(r'campaigns', CampaignViewSet, basename='campaign')
router.register(r'email-templates', EmailTemplateViewSet, basename='emailtemplate')
router.register(r'email-senders', EmailSenderViewSet, basename='emailsender')

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include('accounts.urls')),
    path('api/', include(router.urls)),
    # Public unsubscribe endpoint — short, friendly URL. Mounted outside /api/
    # so the URL injected into emails reads like a normal landing page.
    path('unsubscribe/<str:token>/', UnsubscribeView.as_view(), name='unsubscribe'),
]
