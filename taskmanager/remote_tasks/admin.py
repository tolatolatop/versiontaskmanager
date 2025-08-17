from django.contrib import admin
from .models import TaskConfig, TaskInstance, Webhook

# Register your models here.
admin.site.register(TaskConfig)
admin.site.register(TaskInstance)
admin.site.register(Webhook)
