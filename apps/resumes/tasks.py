from datetime import timedelta

from celery import shared_task
from celery.exceptions import MaxRetriesExceededError, Retry, SoftTimeLimitExceeded
from django.conf import settings
from django.db import InterfaceError, OperationalError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify
from kombu.exceptions import OperationalError as KombuOperationalError

from apps.applications.models import Application, ApplicationStatus
from apps.candidates.models import (
    CandidateProfile,
    ProfileSkill,
    SkillSource,
    TalentPoolEntry,
    TalentPoolSource,
)
from apps.candidates.services import sync_pool_entry_skills
from apps.matching.services import apply_match_to_application, score_candidate_for_vacancy
from apps.vacancies.models import Skill

from .models import BatchStatus, FileProcessingStatus, ResumeProcessingLog, UploadBatch
from .parser import (
    CorruptPDFError,
    EmptyPDFError,
    EncryptedPDFError,
    ResumeParseError,
    ScannedPDFError,
    parse_resume_pdf_bytes,
)
from .validators import is_pdf_magic_header


class TransientResumeError(Exception):
    """Temporary infrastructure or transient error eligible for controlled retry."""


TRANSIENT_RESUME_EXCEPTIONS = (
    TransientResumeError,
    OperationalError,
    InterfaceError,
    TimeoutError,
    ConnectionError,
)


def _get_or_create_skill(name: str) -> Skill:
    clean = Skill.normalize_name(name)
    slug = slugify(clean) or 'skill'
    skill, _ = Skill.objects.get_or_create(
        slug=slug,
        defaults={'name': clean, 'category': 'Technical'},
    )
    return skill


def _mark_log_terminal_error(
    log_id: int,
    *,
    status: str,
    error_code: str,
    error_message: str,
    retry_count: int | None = None,
) -> None:
    now = timezone.now()
    with transaction.atomic():
        log = ResumeProcessingLog.objects.select_for_update().filter(pk=log_id).first()
        if log is None:
            return
        log.candidate_profile = None
        log.talent_pool_entry = None
        log.status = status
        log.error_code = error_code[:60]
        log.error_message = error_message[:500]
        log.processing_started_at = None
        log.processed_at = now
        update_fields = [
            'candidate_profile',
            'talent_pool_entry',
            'status',
            'error_code',
            'error_message',
            'processing_started_at',
            'processed_at',
        ]
        if retry_count is not None:
            log.retry_count = retry_count
            update_fields.append('retry_count')
        log.save(update_fields=update_fields)


def _finalize_batch_for_log(log_id: int) -> None:
    batch_id = (
        ResumeProcessingLog.objects.filter(pk=log_id)
        .values_list('batch_id', flat=True)
        .first()
    )
    if batch_id:
        finalize_batch_counters(str(batch_id))


def process_single_resume_log(log_id: int, *, raise_transient: bool = False) -> str:
    """
    Process one ResumeProcessingLog safely with an atomic claim lock.

    - Claims only PENDING records (idempotent against duplicate dispatch or concurrency).
    - Releases DB locks before reading files or running PyMuPDF extraction.
    - Persists CandidateProfile, TalentPoolEntry, and Application in a short transaction,
      preserving Bug #2 verification isolation and Bug #4 pipeline statuses.
    """
    with transaction.atomic():
        log = (
            ResumeProcessingLog.objects.select_for_update()
            .select_related('batch', 'company', 'batch__vacancy', 'batch__uploaded_by')
            .filter(pk=log_id)
            .first()
        )
        if log is None:
            return FileProcessingStatus.FAILED

        # Idempotency & concurrency guard: never double-process completed, failed,
        # manual-review, or currently executing logs.
        if log.status != FileProcessingStatus.PENDING:
            return log.status

        log.status = FileProcessingStatus.PROCESSING
        log.processing_started_at = timezone.now()
        log.error_code = ''
        log.error_message = ''
        log.save(update_fields=['status', 'processing_started_at', 'error_code', 'error_message'])
        stored_file_field = log.stored_file
        stored_file_name = stored_file_field.name if stored_file_field else ''
        sha256_hash = log.sha256_hash
        company_id = log.company_id
        batch_vacancy_id = log.batch.vacancy_id
        batch_vacancy_company_id = log.batch.vacancy.company_id if log.batch.vacancy_id else None
        uploaded_by = log.batch.uploaded_by

    try:
        if not stored_file_name:
            raise EmptyPDFError('No stored file associated with processing record.')

        with stored_file_field.open('rb') as fh:
            pdf_bytes = fh.read()

        if not is_pdf_magic_header(pdf_bytes):
            raise CorruptPDFError('Invalid PDF header signature (%PDF- missing).')

        catalog_names = list(Skill.objects.values_list('name', flat=True))
        parsed = parse_resume_pdf_bytes(pdf_bytes, extra_skill_names=catalog_names)

        with transaction.atomic():
            locked_log = (
                ResumeProcessingLog.objects.select_for_update()
                .select_related('batch', 'company', 'batch__vacancy')
                .get(pk=log_id)
            )
            if locked_log.status != FileProcessingStatus.PROCESSING:
                return locked_log.status

            # Deduplicate CandidateProfile by email (case-insensitive) first, else by resume SHA-256
            profile = None
            if parsed.email:
                profile = CandidateProfile.objects.filter(email__iexact=parsed.email).first()
            if profile is None and sha256_hash:
                profile = CandidateProfile.objects.filter(resume_sha256=sha256_hash).first()

            if profile is None:
                profile = CandidateProfile.objects.create(
                    full_name=parsed.full_name,
                    email=parsed.email or None,
                    phone=parsed.phone,
                    years_experience=parsed.years_experience,
                    education_level=parsed.education_level,
                    education_summary=parsed.education_summary,
                    experience_summary=parsed.experience_summary,
                    projects_summary=parsed.projects_summary,
                    resume_file=stored_file_name,
                    resume_sha256=sha256_hash,
                    parsed_data_json=parsed.to_dict(),
                    needs_manual_review=parsed.needs_manual_review,
                    review_flags=parsed.review_flags,
                    consent_given=True,
                    consent_updated_at=timezone.now(),
                    last_activity_at=timezone.now(),
                )
            else:
                # Update missing parsed fields without overwriting verified user data
                if not profile.full_name and parsed.full_name:
                    profile.full_name = parsed.full_name
                if not profile.phone and parsed.phone:
                    profile.phone = parsed.phone
                if profile.years_experience is None and parsed.years_experience is not None:
                    profile.years_experience = parsed.years_experience
                if profile.education_level is None and parsed.education_level is not None:
                    profile.education_level = parsed.education_level
                if not profile.education_summary and parsed.education_summary:
                    profile.education_summary = parsed.education_summary
                if not profile.experience_summary and parsed.experience_summary:
                    profile.experience_summary = parsed.experience_summary
                if not profile.projects_summary and parsed.projects_summary:
                    profile.projects_summary = parsed.projects_summary
                if not profile.resume_file:
                    profile.resume_file = stored_file_name
                if not profile.resume_sha256 and sha256_hash:
                    profile.resume_sha256 = sha256_hash
                profile.parsed_data_json = parsed.to_dict()
                profile.last_activity_at = timezone.now()
                profile.save()

            previous_skill_slugs = set(
                profile.profile_skills.values_list('skill__slug', flat=True)
            )
            for sname in parsed.skills:
                skill = _get_or_create_skill(sname)
                ProfileSkill.objects.get_or_create(
                    profile=profile,
                    skill=skill,
                    defaults={'source': SkillSource.PARSED},
                )

            pool_entry, _ = TalentPoolEntry.objects.get_or_create(
                company=locked_log.company,
                candidate_profile=profile,
                defaults={
                    'added_by': uploaded_by,
                    'source': TalentPoolSource.BULK_UPLOAD,
                    'needs_manual_review': parsed.needs_manual_review,
                },
            )
            sync_pool_entry_skills(
                pool_entry,
                profile,
                previous_skill_slugs=previous_skill_slugs,
            )

            if batch_vacancy_id and batch_vacancy_company_id == company_id:
                match = score_candidate_for_vacancy(profile, locked_log.batch.vacancy, pool_entry=pool_entry)
                existing_app = Application.objects.filter(
                    vacancy=locked_log.batch.vacancy,
                    candidate_profile=profile,
                ).first()
                if existing_app is not None:
                    existing_app.talent_pool_entry = pool_entry
                    apply_match_to_application(existing_app, match)
                    existing_app.save(update_fields=[
                        'talent_pool_entry',
                        'compatibility_score',
                        'score_breakdown_json',
                        'matched_skills_json',
                        'missing_skills_json',
                        'needs_manual_review',
                    ])
                else:
                    Application.objects.create(
                        company=locked_log.company,
                        vacancy=locked_log.batch.vacancy,
                        candidate_profile=profile,
                        talent_pool_entry=pool_entry,
                        status=ApplicationStatus.NEW,
                        compatibility_score=match.overall_score,
                        score_breakdown_json=match.to_dict(),
                        matched_skills_json=match.matched_skills,
                        missing_skills_json=match.missing_skills,
                        needs_manual_review=match.needs_manual_review,
                    )

            locked_log.candidate_profile = profile
            locked_log.talent_pool_entry = pool_entry
            locked_log.extracted_summary_json = {
                'email_found': bool(parsed.email),
                'skills_count': len(parsed.skills),
                'years_experience': parsed.years_experience,
                'education_level': parsed.education_level,
                'review_flags': parsed.review_flags,
            }
            locked_log.status = (
                FileProcessingStatus.MANUAL_REVIEW_REQUIRED
                if parsed.needs_manual_review
                else FileProcessingStatus.COMPLETED
            )
            locked_log.error_code = ''
            locked_log.error_message = ''
            locked_log.processing_started_at = None
            locked_log.processed_at = timezone.now()
            locked_log.save()
            return locked_log.status

    except SoftTimeLimitExceeded:
        _mark_log_terminal_error(
            log_id,
            status=FileProcessingStatus.FAILED,
            error_code='TASK_TIMEOUT',
            error_message='Resume processing exceeded the time limit and was stopped safely.',
        )
        return FileProcessingStatus.FAILED

    except ScannedPDFError as exc:
        _mark_log_terminal_error(
            log_id,
            status=FileProcessingStatus.MANUAL_REVIEW_REQUIRED,
            error_code=exc.code,
            error_message=str(exc),
        )
        return FileProcessingStatus.MANUAL_REVIEW_REQUIRED

    except FileNotFoundError:
        _mark_log_terminal_error(
            log_id,
            status=FileProcessingStatus.FAILED,
            error_code='MISSING_STORED_FILE',
            error_message='Stored PDF file could not be found on disk.',
        )
        return FileProcessingStatus.FAILED

    except (EmptyPDFError, CorruptPDFError, EncryptedPDFError, ResumeParseError) as exc:
        _mark_log_terminal_error(
            log_id,
            status=FileProcessingStatus.FAILED,
            error_code=exc.code,
            error_message=str(exc),
        )
        return FileProcessingStatus.FAILED

    except TRANSIENT_RESUME_EXCEPTIONS as exc:
        if raise_transient:
            raise
        _mark_log_terminal_error(
            log_id,
            status=FileProcessingStatus.FAILED,
            error_code='TRANSIENT_ERROR',
            error_message=str(exc)[:500],
        )
        return FileProcessingStatus.FAILED

    except Exception as exc:
        _mark_log_terminal_error(
            log_id,
            status=FileProcessingStatus.FAILED,
            error_code='UNEXPECTED_ERROR',
            error_message=str(exc)[:500],
        )
        return FileProcessingStatus.FAILED


def finalize_batch_counters(batch_id: str) -> UploadBatch:
    """Atomically recompute UploadBatch totals and status from child logs."""
    with transaction.atomic():
        batch = UploadBatch.objects.select_for_update().get(pk=batch_id)
        logs = batch.logs.all()
        total = logs.count()
        completed = logs.filter(status=FileProcessingStatus.COMPLETED).count()
        manual = logs.filter(status=FileProcessingStatus.MANUAL_REVIEW_REQUIRED).count()
        failed = logs.filter(status=FileProcessingStatus.FAILED).count()
        processing = logs.filter(status=FileProcessingStatus.PROCESSING).count()
        pending = logs.filter(status=FileProcessingStatus.PENDING).count()
        processed = completed + manual + failed

        batch.total_files = total
        batch.processed_files = processed
        batch.successful_files = completed + manual
        batch.manual_review_files = manual
        batch.failed_files = failed

        if total == 0:
            batch.status = BatchStatus.COMPLETED
            batch.completed_at = batch.completed_at or timezone.now()
        elif processing > 0:
            batch.status = BatchStatus.PROCESSING
            batch.completed_at = None
        elif pending > 0:
            batch.status = BatchStatus.PROCESSING if processed > 0 else BatchStatus.PENDING
            batch.completed_at = None
        elif failed == total:
            batch.status = BatchStatus.FAILED
            batch.completed_at = timezone.now()
        elif failed > 0:
            batch.status = BatchStatus.PARTIAL
            batch.completed_at = timezone.now()
        else:
            batch.status = BatchStatus.COMPLETED
            batch.completed_at = timezone.now()

        batch.save(update_fields=[
            'total_files',
            'processed_files',
            'successful_files',
            'manual_review_files',
            'failed_files',
            'status',
            'completed_at',
        ])
        return batch


@shared_task(
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=getattr(settings, 'CELERY_TASK_SOFT_TIME_LIMIT', 60),
    time_limit=getattr(settings, 'CELERY_TASK_TIME_LIMIT', 90),
)
def process_single_resume_task(self, log_id: int) -> str:
    """Execute one resume log in Celery with controlled exponential backoff retries."""
    max_retries = int(getattr(settings, 'SKILLMATCH_RESUME_MAX_RETRIES', 3))
    backoff_base = int(getattr(settings, 'SKILLMATCH_RESUME_RETRY_BACKOFF_BASE', 10))
    attempt = int(getattr(self.request, 'retries', 0) or 0)

    try:
        return process_single_resume_log(log_id, raise_transient=True)
    except TRANSIENT_RESUME_EXCEPTIONS as exc:
        if attempt >= max_retries:
            _mark_log_terminal_error(
                log_id,
                status=FileProcessingStatus.FAILED,
                error_code='MAX_RETRIES_EXCEEDED',
                error_message=f'Temporary error persisted after {attempt} retry attempt(s): {str(exc)[:380]}',
                retry_count=attempt,
            )
            return FileProcessingStatus.FAILED

        next_attempt = attempt + 1
        countdown = min(backoff_base * (2 ** attempt), 300)
        with transaction.atomic():
            log = ResumeProcessingLog.objects.select_for_update().filter(pk=log_id).first()
            if log is not None:
                log.status = FileProcessingStatus.PENDING
                log.processing_started_at = None
                log.retry_count = next_attempt
                log.error_code = 'TRANSIENT_RETRY'
                log.error_message = f'Temporary error (retry {next_attempt}/{max_retries}): {str(exc)[:380]}'
                log.save(update_fields=[
                    'status',
                    'processing_started_at',
                    'retry_count',
                    'error_code',
                    'error_message',
                ])
        _finalize_batch_for_log(log_id)

        try:
            raise self.retry(exc=exc, countdown=countdown, max_retries=max_retries)
        except MaxRetriesExceededError:
            _mark_log_terminal_error(
                log_id,
                status=FileProcessingStatus.FAILED,
                error_code='MAX_RETRIES_EXCEEDED',
                error_message=f'Temporary error persisted after {attempt} retry attempt(s): {str(exc)[:380]}',
                retry_count=attempt,
            )
            return FileProcessingStatus.FAILED
        except Retry:
            raise
        except (KombuOperationalError, ConnectionError, TimeoutError, OSError) as broker_exc:
            batch_id = (
                ResumeProcessingLog.objects.filter(pk=log_id)
                .values_list('batch_id', flat=True)
                .first()
            )
            if batch_id:
                UploadBatch.objects.filter(pk=batch_id).update(
                    dispatch_error=f'Queue broker unavailable while scheduling retry: {str(broker_exc)[:300]}'
                )
            return FileProcessingStatus.PENDING
    finally:
        _finalize_batch_for_log(log_id)


def dispatch_batch_tasks(batch: UploadBatch, *, log_ids: list[int] | None = None) -> dict:
    """
    Queue PENDING resume logs for asynchronous Celery execution.

    Never falls back to synchronous PDF parsing inside web requests; on broker
    outage, preserves PENDING logs and records batch.dispatch_error for safe retry.
    """
    qs = batch.logs.filter(status=FileProcessingStatus.PENDING).order_by('id')
    if log_ids is not None:
        qs = qs.filter(pk__in=log_ids)
    target_ids = list(qs.values_list('id', flat=True))

    if not target_ids:
        with transaction.atomic():
            locked_batch = UploadBatch.objects.select_for_update().get(pk=batch.pk)
            if locked_batch.dispatch_error:
                locked_batch.dispatch_error = ''
                locked_batch.save(update_fields=['dispatch_error'])
        finalize_batch_counters(str(batch.id))
        return {'queued': 0, 'failed': 0, 'error': ''}

    queued = 0
    for log_id in target_ids:
        try:
            process_single_resume_task.delay(log_id)
            queued += 1
        except Exception as exc:
            err_msg = (
                f'Background processing queue is temporarily unavailable ({str(exc)[:240]}). '
                'Your uploaded resumes were saved safely; retry queue dispatch once Redis is available.'
            )
            with transaction.atomic():
                locked_batch = UploadBatch.objects.select_for_update().get(pk=batch.pk)
                locked_batch.dispatch_error = err_msg
                locked_batch.save(update_fields=['dispatch_error'])
            finalize_batch_counters(str(batch.id))
            return {'queued': queued, 'failed': len(target_ids) - queued, 'error': err_msg}

    with transaction.atomic():
        locked_batch = UploadBatch.objects.select_for_update().get(pk=batch.pk)
        locked_batch.dispatch_error = ''
        has_active = locked_batch.logs.filter(
            status__in=[FileProcessingStatus.PENDING, FileProcessingStatus.PROCESSING]
        ).exists()
        if has_active:
            locked_batch.status = BatchStatus.PROCESSING
            locked_batch.completed_at = None
        locked_batch.save(update_fields=['dispatch_error', 'status', 'completed_at'])

    if not has_active:
        finalize_batch_counters(str(batch.id))

    return {'queued': queued, 'failed': 0, 'error': ''}


@shared_task(bind=True)
def process_upload_batch_task(self, batch_id: str):
    """Queue all PENDING logs in a batch as independent per-file Celery tasks."""
    batch = UploadBatch.objects.get(pk=batch_id)
    dispatch_batch_tasks(batch)
    return str(batch_id)


def retry_single_failed_log(log: ResumeProcessingLog) -> dict:
    """Reset a single FAILED log with stored_file back to PENDING and dispatch it."""
    with transaction.atomic():
        locked = ResumeProcessingLog.objects.select_for_update().select_related('batch').get(pk=log.pk)
        if locked.status != FileProcessingStatus.FAILED or not locked.stored_file:
            return {'queued': 0, 'failed': 0, 'error': 'This resume log cannot be retried.'}

        locked.status = FileProcessingStatus.PENDING
        locked.processing_started_at = None
        locked.error_code = ''
        locked.error_message = ''
        locked.processed_at = None
        locked.retry_count = 0
        locked.save(update_fields=[
            'status',
            'processing_started_at',
            'error_code',
            'error_message',
            'processed_at',
            'retry_count',
        ])

    finalize_batch_counters(str(log.batch_id))
    return dispatch_batch_tasks(log.batch, log_ids=[log.id])


def retry_failed_logs_for_batch(batch: UploadBatch) -> dict:
    """Reset all retryable FAILED logs in a batch back to PENDING and dispatch them."""
    with transaction.atomic():
        failed_logs = list(
            ResumeProcessingLog.objects.select_for_update()
            .filter(batch=batch, status=FileProcessingStatus.FAILED)
            .exclude(stored_file='')
            .exclude(stored_file__isnull=True)
            .order_by('id')
        )
        reset_ids: list[int] = []
        for item in failed_logs:
            item.status = FileProcessingStatus.PENDING
            item.processing_started_at = None
            item.error_code = ''
            item.error_message = ''
            item.processed_at = None
            item.retry_count = 0
            item.save(update_fields=[
                'status',
                'processing_started_at',
                'error_code',
                'error_message',
                'processed_at',
                'retry_count',
            ])
            reset_ids.append(item.id)

    if not reset_ids:
        return {'queued': 0, 'failed': 0, 'error': 'No failed files with stored PDFs are eligible for retry.'}

    finalize_batch_counters(str(batch.id))
    return dispatch_batch_tasks(batch, log_ids=reset_ids)


def recover_stale_processing_logs(
    *,
    stale_seconds: int | None = None,
    batch: UploadBatch | None = None,
    re_dispatch: bool = True,
) -> dict:
    """
    Safely recover ResumeProcessingLog rows stuck in PROCESSING beyond stale_seconds.

    Actively running logs younger than stale_seconds are untouched.
    """
    threshold = int(
        stale_seconds
        if stale_seconds is not None
        else getattr(settings, 'SKILLMATCH_STALE_PROCESSING_SECONDS', 300)
    )
    max_retries = int(getattr(settings, 'SKILLMATCH_RESUME_MAX_RETRIES', 3))
    now = timezone.now()
    cutoff = now - timedelta(seconds=threshold)

    recovered_by_batch: dict[str, list[int]] = {}
    affected_batch_ids: set[str] = set()
    recovered_count = 0
    exhausted_count = 0

    with transaction.atomic():
        stale_qs = ResumeProcessingLog.objects.select_for_update().filter(
            status=FileProcessingStatus.PROCESSING
        ).filter(
            Q(processing_started_at__lt=cutoff)
            | Q(processing_started_at__isnull=True, created_at__lt=cutoff)
        )
        if batch is not None:
            stale_qs = stale_qs.filter(batch=batch)

        for item in stale_qs.order_by('id'):
            b_id = str(item.batch_id)
            affected_batch_ids.add(b_id)
            if item.retry_count < max_retries:
                item.status = FileProcessingStatus.PENDING
                item.processing_started_at = None
                item.retry_count += 1
                item.error_code = 'STALE_RECOVERED'
                item.error_message = (
                    f'Worker stopped or timed out while processing; re-queued (attempt {item.retry_count}/{max_retries}).'
                )
                item.save(update_fields=[
                    'status',
                    'processing_started_at',
                    'retry_count',
                    'error_code',
                    'error_message',
                ])
                recovered_by_batch.setdefault(b_id, []).append(item.id)
                recovered_count += 1
            else:
                item.status = FileProcessingStatus.FAILED
                item.processing_started_at = None
                item.error_code = 'STALE_MAX_RETRIES'
                item.error_message = f'Processing stalled repeatedly and exceeded max retries ({max_retries}).'
                item.processed_at = now
                item.save(update_fields=[
                    'status',
                    'processing_started_at',
                    'error_code',
                    'error_message',
                    'processed_at',
                ])
                exhausted_count += 1

    for b_id in affected_batch_ids:
        finalize_batch_counters(b_id)

    queued_count = 0
    dispatch_error = ''
    if re_dispatch and recovered_by_batch:
        for b_id, ids in recovered_by_batch.items():
            target_batch = UploadBatch.objects.get(pk=b_id)
            res = dispatch_batch_tasks(target_batch, log_ids=ids)
            queued_count += res['queued']
            if res['error']:
                dispatch_error = res['error']

    return {
        'recovered': recovered_count,
        'exhausted': exhausted_count,
        'queued': queued_count,
        'batches': len(affected_batch_ids),
        'error': dispatch_error,
    }


@shared_task(bind=True)
def recover_stale_processing_batches_task(self):
    """Periodic Beat task to recover orphaned PROCESSING resume logs."""
    return recover_stale_processing_logs(re_dispatch=True)
