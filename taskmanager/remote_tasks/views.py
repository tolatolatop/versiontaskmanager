from django.shortcuts import render
from rest_framework import viewsets
from .models import TaskConfig, TaskInstance, Webhook
from .serializers import TaskConfigSerializer, TaskInstanceSerializer, WebhookSerializer


class TaskInstanceViewSet(viewsets.ModelViewSet):
    queryset = TaskInstance.objects.all()
    serializer_class = TaskInstanceSerializer


class WebhookViewSet(viewsets.ModelViewSet):
    queryset = Webhook.objects.all()
    serializer_class = WebhookSerializer
