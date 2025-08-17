from rest_framework import serializers
from .models import TaskConfig, TaskInstance, Webhook


class TaskConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskConfig
        fields = "__all__"
        read_only_fields = ["created_at", "updated_at"]


class TaskInstanceSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskInstance
        fields = "__all__"
        read_only_fields = ["created_at", "updated_at"]


class WebhookSerializer(serializers.ModelSerializer):
    class Meta:
        model = Webhook
        fields = "__all__"
        read_only_fields = ["created_at", "updated_at"]
