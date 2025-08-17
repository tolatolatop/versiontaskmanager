from celery import shared_task
import requests as rq
from datetime import timedelta, timezone, now
from .models import TaskInstance
from .serializers import TaskInstanceSerializer


@shared_task
def task_event_handler(task_instance_id, event_type, event_data):
    task_instance = TaskInstance.objects.get(id=task_instance_id)
    data = {
        "task_instance": TaskInstanceSerializer(task_instance).data,
        "event_type": event_type,
        "event_data": event_data
    }
    for webhook in task_instance.task_config.webhooks.all():
        webhook_config = {
            "url": webhook.url,
            "token": webhook.token
        }
        send_event(webhook_config=webhook_config, data=data)


def send_event(webhook_config, data):
    headers = {}
    if webhook_config["token"] is not None:
        headers["Authorization"] = f"Bearer {webhook_config['token']}"
    try:
        rq.post(webhook_config["url"], json=data, headers=headers, timeout=10)
    except Exception as e:
        print(f"Error sending event to webhook {webhook_config['url']}: {e}")
        return False
    return True


@shared_task
def no_finishd_task_monitor():
    set_failed_when_timeout()
    all_task_instances = TaskInstance.objects.filter(
        status__in=[TaskInstance.PENDING, TaskInstance.RUNNING]
    )
    for task_instance in all_task_instances:
        if task_instance.status == TaskInstance.PENDING:
            check_pending_task.delay(task_instance.id)
        elif task_instance.status == TaskInstance.RUNNING:
            check_running_task.delay(task_instance.id)


def set_failed_when_timeout():
    """
    如果任务状态超过1天没更新，直接设置为失败
    """
    task_instances = TaskInstance.objects.filter(
        status__in=[TaskInstance.PENDING, TaskInstance.RUNNING])
    for task_instance in task_instances:
        if task_instance.updated_at < timezone.now() - timedelta(days=1):
            task_instance.status = TaskInstance.FAILED
            task_instance.save()


def check_pending_task(task_instance_id):
    task_instance = TaskInstance.objects.get(id=task_instance_id)
    if task_instance.task_config.type == "demo":
        check_demo_task_status(task_instance)


def check_running_task(task_instance_id):
    task_instance = TaskInstance.objects.get(id=task_instance_id)
    if task_instance.task_config.type == "demo":
        check_demo_task_status(task_instance)


def check_demo_task_status(task_instance: TaskInstance):
    """
    如果距离上次更新超过10s,进入下一个状态
    """
    if task_instance.updated_at < timezone.now() - timedelta(seconds=10):
        if task_instance.status == TaskInstance.PENDING:
            task_instance.status = TaskInstance.RUNNING
            task_instance.save()
        elif task_instance.status == TaskInstance.RUNNING:
            task_instance.status = TaskInstance.COMPLETED
            task_instance.save()
