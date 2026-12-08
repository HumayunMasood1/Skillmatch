from datetime import timedelta
from celery import shared_task
from django.conf import settings
from django.utils import timezone

from apps.accounts.models import User
from apps.candidates.models import CandidateProfile
from .models import AuditAction
from .services import record_audit


def run_retention_purge(months: int | None = None) -> dict:
    """Enforce 12-month inactive-record retention policy and scheduled deletions."""
    retention_months = months or getattr(settings, 'SKILLMATCH_RETENTION_MONTHS', 12)
    cutoff = timezone.now() - timedelta(days=30 * retention_months)

    stale_profiles = CandidateProfile.objects.filter(
        is_anonymized=False,
        last_activity_at__lt=cutoff,
    )
    anonymized_count = 0
    for profile in stale_profiles:
        if profile.resume_file:
            profile.resume_file.delete(save=False)
        profile.full_name = f'Anonymized Record #{profile.pk}'
        profile.email = None
        profile.phone = ''
        profile.headline = ''
        profile.education_summary = ''
        profile.experience_summary = ''
        profile.projects_summary = ''
        profile.parsed_data_json = {}
        profile.is_anonymized = True
        profile.save()
        anonymized_count += 1

    # Also finalize users whose scheduled deletion window has arrived
    now = timezone.now()
    deleted_users = 0
    due_users = User.objects.filter(
        deletion_scheduled_for__isnull=False,
        deletion_scheduled_for__lte=now,
        is_active=True,
    )
    for user in due_users:
        user.is_active = False
        user.full_name = f'Deleted User #{user.pk}'
        user.email = f'deleted_{user.pk}@anonymized.local'
        user.set_unusable_password()
        user.save()
        deleted_users += 1

    record_audit(
        action=AuditAction.RETENTION_PURGE,
        target_type='RetentionPolicy',
        target_id=f'{retention_months}m',
        metadata={
            'anonymized_profiles': anonymized_count,
            'deactivated_users': deleted_users,
        },
    )
    return {'anonymized_profiles': anonymized_count, 'deactivated_users': deleted_users}


@shared_task
def enforce_retention_policy_task():
    return run_retention_purge()
