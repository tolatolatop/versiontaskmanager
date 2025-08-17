from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import TaskInstanceViewSet, WebhookViewSet

router = DefaultRouter()
router.register(r'task-instances', TaskInstanceViewSet,
                basename='task-instances')
router.register(r'webhooks', WebhookViewSet, basename='webhooks')

urlpatterns = [
    path('', include(router.urls)),
]
