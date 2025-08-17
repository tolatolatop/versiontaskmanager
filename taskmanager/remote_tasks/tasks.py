from celery import shared_task
import requests as rq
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
