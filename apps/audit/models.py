from django.conf import settings
from django.db import models
from apps.companies.models import Company


class AuditAction(models.TextChoices):
    PROFILE_VIEWED = 'PROFILE_VIEWED', 'Candidate Profile Accessed'
    RESUME_DOWNLOADED = 'RESUME_DOWNLOADED', 'Resume Downloaded'
    CANDIDATE_SHORTLISTED = 'CANDIDATE_SHORTLISTED', 'Candidate Shortlisted'
    APPLICATION_STATUS_CHANGED = 'APPLICATION_STATUS_CHANGED', 'Application Status Changed'
    CONSENT_UPDATED = 'CONSENT_UPDATED', 'Candidate Consent Updated'
    DELETION_REQUESTED = 'DELETION_REQUESTED', 'Data Deletion Requested'
    BULK_UPLOAD_STARTED = 'BULK_UPLOAD_STARTED', 'Bulk Upload Initiated'
    VACANCY_PUBLISHED = 'VACANCY_PUBLISHED', 'Vacancy Published'
    PROFILE_LINKED = 'PROFILE_LINKED', 'Candidate Profile Verified & Linked'
    RETENTION_PURGE = 'RETENTION_PURGE', '12-Month Retention Policy Executed'
    CANDIDATE_ASSIGNED = 'CANDIDATE_ASSIGNED', 'Candidate Assigned to Vacancy'


class AuditLog(models.Model):
    """Stores security & compliance events without unnecessary personal information."""
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='audit_logs',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_events',
    )
    action = models.CharField(
        max_length=40,
        choices=AuditAction.choices,
        db_index=True,
    )
    target_type = models.CharField(max_length=64)
    target_id = models.CharField(max_length=64)
    metadata_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'sm_audit_logs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'action', '-created_at']),
            models.Index(fields=['actor', '-created_at']),
        ]

    def __str__(self):
        return f'{self.action} ({self.target_type}:{self.target_id})'
