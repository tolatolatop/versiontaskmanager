from django.db import models
from django.utils import timezone


class MetaForm(models.Model):
    """元表单定义：用于描述表单结构、输入输出、执行方式等"""
    Name = models.CharField("表单名称", max_length=128)
    Version = models.IntegerField("表单版本")
    Description = models.TextField("表单描述", blank=True)

    MetaSchemas = models.JSONField("表单结构定义")  # { input, output, error }
    # {type, value, retry?, idempotency_key?}
    HandlerRef = models.JSONField("服务执行接口")

    Trigger = models.CharField(
        "触发方式",
        max_length=16,
        choices=[("auto", "自动触发"), ("manual", "手动触发")],
        default="manual"
    )

    InputBindings = models.JSONField("输入字段绑定", default=dict)

    created_at = models.DateTimeField("创建时间", default=timezone.now)
    updated_at = models.DateTimeField("修改时间", auto_now=True)

    class Meta:
        verbose_name = "元表单"
        verbose_name_plural = "元表单"
        unique_together = ("Name", "Version")

    def __str__(self):
        return f"{self.Name} v{self.Version}"


class Workflow(models.Model):
    """工作流定义：由多个表单组成，指定使用哪些 MetaForm"""
    Name = models.CharField("工作流名称", max_length=128)
    Version = models.IntegerField("工作流版本")
    MetaForms = models.JSONField("引用表单列表", default=list)

    created_at = models.DateTimeField("创建时间", default=timezone.now)
    updated_at = models.DateTimeField("修改时间", auto_now=True)

    def get_metaforms(self):
        """根据 MetaForms 查询表单定义"""
        return MetaForm.objects.filter(Name__in=self.MetaForms)

    class Meta:
        verbose_name = "工作流定义"
        verbose_name_plural = "工作流定义"
        unique_together = ("Name", "Version")

    def __str__(self):
        return f"{self.Name} v{self.Version}"


class Instance(models.Model):
    """工作流实例：用于运行时保存状态、上下文和任务执行情况"""
    WorkflowName = models.CharField("所属工作流", max_length=128)
    WorkflowVersion = models.IntegerField("工作流版本")

    Status = models.CharField(
        "实例状态",
        max_length=16,
        choices=[
            ("PENDING", "等待启动"),
            ("RUNNING", "运行中"),
            ("WAITING", "等待输入"),
            ("COMPLETED", "已完成"),
            ("FAILED", "失败"),
            ("CANCELED", "已取消"),
        ],
        default="RUNNING"
    )

    Context = models.JSONField("上下文变量", default=dict)
    Executions = models.JSONField("任务执行状态", default=dict)
    TriggerHistory = models.JSONField("触发日志", default=list, blank=True)

    created_at = models.DateTimeField("创建时间", default=timezone.now)
    updated_at = models.DateTimeField("修改时间", auto_now=True)

    class Meta:
        verbose_name = "工作流实例"
        verbose_name_plural = "工作流实例"
        indexes = [
            models.Index(fields=["WorkflowName", "WorkflowVersion"]),
        ]

    def __str__(self):
        return f"实例 {self.id} - {self.WorkflowName} v{self.WorkflowVersion} [{self.Status}]"

    def get_workflow(self):
        """根据 WorkflowName + Version 查询对应 Workflow"""
        return Workflow.objects.get(Name=self.WorkflowName, Version=self.WorkflowVersion)

    def get_metaform(self, form_name, form_version):
        """根据名称+版本查询表单定义"""
        return MetaForm.objects.get(Name=form_name, Version=form_version)

    def get_current_tasks(self):
        """返回当前可执行（READY 且 manual）的任务名与已解析输入"""
        ready_tasks = []
        for form_name, exec_info in self.Executions.items():
            if exec_info.get("Status") == "READY" and exec_info.get("Trigger") == "manual":
                ready_tasks.append({
                    "FormName": form_name,
                    "Input": exec_info.get("ResolvedInput", {})
                })
        return ready_tasks
