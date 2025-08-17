from django.db import models

# Create your models here.


class TaskConfig(models.Model):
    name = models.CharField("任务名称", max_length=255)
    description = models.TextField("任务描述")
    type = models.CharField("任务类型", max_length=255)
    config = models.JSONField("任务配置")
    token = models.CharField("任务token", max_length=255)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "任务配置"
        verbose_name_plural = "任务配置"

    def __str__(self):
        return self.name


class TaskInstance(models.Model):
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("RUNNING", "Running"),
        ("COMPLETED", "Completed"),
        ("FAILED", "Failed"),
    ]

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"

    task_config = models.ForeignKey(
        TaskConfig, on_delete=models.CASCADE, verbose_name="任务配置"
    )
    run_params = models.JSONField("运行参数")
    status = models.CharField("任务状态", max_length=255, choices=STATUS_CHOICES)
    result = models.JSONField("任务结果")
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "任务实例"
        verbose_name_plural = "任务实例"

    def __str__(self):
        return self.task_config.name


class Webhook(models.Model):
    url = models.URLField("Webhook URL", max_length=255)
    token = models.CharField("Webhook Token", max_length=255)
    task_config = models.ForeignKey(
        TaskConfig, on_delete=models.CASCADE, verbose_name="任务配置",
        null=True, blank=True
    )
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "Webhook"
        verbose_name_plural = "Webhook"

    def __str__(self):
        return self.url
