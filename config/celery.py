import os
from celery import Celery
from celery.schedules import crontab

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

app = Celery('skillmatch')
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()

app.conf.beat_schedule = {
    'enforce-12-month-inactive-retention-daily': {
        'task': 'apps.audit.tasks.enforce_retention_policy_task',
        'schedule': crontab(hour=2, minute=30),
    },
    'recover-stale-resume-processing-every-5m': {
        'task': 'apps.resumes.tasks.recover_stale_processing_batches_task',
        'schedule': crontab(minute='*/5'),
    },
}
