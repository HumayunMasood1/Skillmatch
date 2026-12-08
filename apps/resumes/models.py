import uuid
from django.conf import settings
from django.db import models
from apps.candidates.models import CandidateProfile, TalentPoolEntry
from apps.companies.models import Company
from apps.vacancies.models import JobVacancy


class BatchStatus(models.TextChoices):
    PENDING = 'PENDING', 'Pending'
    PROCESSING = 'PROCESSING', 'Processing'
    COMPLETED = 'COMPLETED', 'Completed'
    PARTIAL = 'PARTIAL', 'Completed with Errors'
    FAILED = 'FAILED', 'Failed'


class FileProcessingStatus(models.TextChoices):
    PENDING = 'PENDING', 'Pending'
    PROCESSING = 'PROCESSING', 'Processing'
    COMPLETED = 'COMPLETED', 'Completed'
    FAILED = 'FAILED', 'Failed'
    MANUAL_REVIEW_REQUIRED = 'MANUAL_REVIEW_REQUIRED', 'Manual Review Required'


class UploadBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='upload_batches',
    )
    vacancy = models.ForeignKey(
        JobVacancy,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='upload_batches',
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='upload_batches',
    )
    attestation_accepted = models.BooleanField(default=False)
    attestation_text = models.CharField(
        max_length=320,
        default='I confirm our organization has lawful consent or legitimate basis to process these candidate resumes.',
    )
    total_files = models.PositiveIntegerField(default=0)
    processed_files = models.PositiveIntegerField(default=0)
    successful_files = models.PositiveIntegerField(default=0)
    failed_files = models.PositiveIntegerField(default=0)
    manual_review_files = models.PositiveIntegerField(default=0)
    total_size_bytes = models.BigIntegerField(default=0)
    status = models.CharField(
        max_length=24,
        choices=BatchStatus.choices,
        default=BatchStatus.PENDING,
        db_index=True,
    )
    dispatch_error = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'sm_upload_batches'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', '-created_at']),
        ]

    def __str__(self):
        return f'Batch {str(self.id)[:8]} ({self.company.name})'

    @property
    def progress_percent(self):
        if self.total_files <= 0:
            return 0
        return int(round((self.processed_files / self.total_files) * 100))

    @property
    def pending_files(self):
        return self.logs.filter(status=FileProcessingStatus.PENDING).count()

    @property
    def processing_files(self):
        return self.logs.filter(status=FileProcessingStatus.PROCESSING).count()


class ResumeProcessingLog(models.Model):
    batch = models.ForeignKey(
        UploadBatch,
        on_delete=models.CASCADE,
        related_name='logs',
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='resume_logs',
    )
    original_filename = models.CharField(max_length=255)
    file_size_bytes = models.BigIntegerField(default=0)
    sha256_hash = models.CharField(max_length=64, blank=True, default='', db_index=True)
    stored_file = models.FileField(upload_to='resumes/batches/%Y/%m/', null=True, blank=True)
    status = models.CharField(
        max_length=30,
        choices=FileProcessingStatus.choices,
        default=FileProcessingStatus.PENDING,
        db_index=True,
    )
    error_code = models.CharField(max_length=60, blank=True, default='')
    error_message = models.TextField(blank=True, default='')
    retry_count = models.PositiveSmallIntegerField(default=0)
    processing_started_at = models.DateTimeField(null=True, blank=True, db_index=True)
    extracted_summary_json = models.JSONField(default=dict, blank=True)
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='processing_logs',
    )
    talent_pool_entry = models.ForeignKey(
        TalentPoolEntry,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='processing_logs',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'sm_resume_processing_logs'
        ordering = ['id']
        indexes = [
            models.Index(fields=['batch', 'status']),
            models.Index(fields=['company', 'sha256_hash']),
        ]

    def __str__(self):
        return f'{self.original_filename} [{self.status}]'

    @property
    def is_retryable(self):
        return self.status == FileProcessingStatus.FAILED and bool(self.stored_file)
