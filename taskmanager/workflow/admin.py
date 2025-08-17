# 在 workflow/admin.py 中注册
from django.contrib import admin
from .models import MetaForm, Workflow, Instance


@admin.register(MetaForm)
class MetaFormAdmin(admin.ModelAdmin):
    list_display = ("Name", "Version", "Trigger", "HandlerRef", "MetaSchemas",
                    "InputBindings", "Description")
    list_filter = ("Name", "Version")
    search_fields = ("Name", "Version")


@admin.register(Workflow)
class WorkflowAdmin(admin.ModelAdmin):
    list_display = ("Name", "Version", "MetaForms")
    list_filter = ("Name", "Version")
    search_fields = ("Name", "Version")


@admin.register(Instance)
class InstanceAdmin(admin.ModelAdmin):
    list_display = ("id", "WorkflowName", "WorkflowVersion",
                    "Status", "Context", "Executions", "TriggerHistory")
    search_fields = ("WorkflowName",)
