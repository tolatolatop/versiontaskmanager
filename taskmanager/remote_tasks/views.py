from django.shortcuts import render
from rest_framework import viewsets
from .models import TaskConfig, TaskInstance, Webhook
from .serializers import TaskConfigSerializer, TaskInstanceSerializer, WebhookSerializer
from .tasks import task_event_handler


class TaskInstanceViewSet(viewsets.ModelViewSet):
    queryset = TaskInstance.objects.all()
    serializer_class = TaskInstanceSerializer

    def perform_create(self, serializer):
        task_instance = serializer.save()
        task_event_handler.delay(task_instance.id, "create", {})

    def perform_update(self, serializer):
        task_instance = serializer.save()
        task_event_handler.delay(task_instance.id, "update", {})


class WebhookViewSet(viewsets.ModelViewSet):
    queryset = Webhook.objects.all()
    serializer_class = WebhookSerializer
