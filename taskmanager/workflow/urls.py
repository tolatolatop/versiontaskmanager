from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import MetaFormViewSet, WorkflowViewSet, InstanceViewSet

router = DefaultRouter()
router.register(r"metaforms", MetaFormViewSet, basename="metaform")
router.register(r"workflows", WorkflowViewSet, basename="workflow")
router.register(r"instances", InstanceViewSet, basename="instance")

urlpatterns = [
    path("", include(router.urls)),
]
