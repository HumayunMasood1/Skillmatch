from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.audit.models import AuditAction
from apps.audit.services import record_audit
from apps.companies.permissions import recruiter_required
from apps.vacancies.models import JobVacancy

from .models import BatchStatus, FileProcessingStatus, ResumeProcessingLog, UploadBatch
from .tasks import (
    dispatch_batch_tasks,
    finalize_batch_counters,
    recover_stale_processing_logs,
    retry_failed_logs_for_batch,
    retry_single_failed_log,
)
from .validators import compute_sha256, validate_bulk_upload_request


@recruiter_required()
def bulk_upload_view(request):
    company = request.active_company
    vacancies = JobVacancy.objects.filter(company=company).order_by('-created_at')

    if request.method == 'POST':
        files = request.FILES.getlist('resumes')
        attestation = request.POST.get('attestation_accepted') == 'on'
        vacancy_id = request.POST.get('vacancy_id') or None
        vacancy = None
        if vacancy_id:
            vacancy = get_object_or_404(JobVacancy, pk=vacancy_id, company=company)

        validation = validate_bulk_upload_request(files, attestation_accepted=attestation)
        if not validation.is_valid:
            for err in validation.errors:
                messages.error(request, err)
            return render(request, 'resumes/bulk_upload.html', {
                'vacancies': vacancies,
                'selected_vacancy_id': vacancy_id,
            })

        with transaction.atomic():
            batch = UploadBatch.objects.create(
                company=company,
                vacancy=vacancy,
                uploaded_by=request.user,
                attestation_accepted=True,
                total_files=len(files),
                total_size_bytes=validation.total_size_bytes,
                status=BatchStatus.PENDING,
            )
            seen_hashes: set[str] = set()
            for f in files:
                raw = f.read()
                sha = compute_sha256(raw)
                f.seek(0)
                if sha in seen_hashes:
                    ResumeProcessingLog.objects.create(
                        batch=batch,
                        company=company,
                        original_filename=f.name[:255],
                        file_size_bytes=f.size,
                        sha256_hash=sha,
                        status=FileProcessingStatus.FAILED,
                        error_code='DUPLICATE_IN_BATCH',
                        error_message='Duplicate PDF file detected within the same upload batch.',
                    )
                    continue
                seen_hashes.add(sha)
                ResumeProcessingLog.objects.create(
                    batch=batch,
                    company=company,
                    original_filename=f.name[:255],
                    file_size_bytes=f.size,
                    sha256_hash=sha,
                    stored_file=f,
                )

            record_audit(
                action=AuditAction.BULK_UPLOAD_STARTED,
                target_type='UploadBatch',
                target_id=batch.id,
                actor=request.user,
                company=company,
                metadata={
                    'total_files': len(files),
                    'vacancy_id': vacancy.id if vacancy else None,
                },
            )

        # Recompute initial counters (e.g. DUPLICATE_IN_BATCH failures) and dispatch after commit.
        # Never block web workers by synchronously parsing PDFs if the broker is unavailable.
        finalize_batch_counters(str(batch.id))
        dispatch_result = dispatch_batch_tasks(batch)
        if dispatch_result['error']:
            messages.error(request, dispatch_result['error'])
        elif dispatch_result['queued'] > 0:
            messages.success(
                request,
                f'Batch {str(batch.id)[:8]} queued for background processing ({dispatch_result["queued"]} file(s)).',
            )
        else:
            messages.warning(
                request,
                f'Batch {str(batch.id)[:8]} had no unique files eligible for processing.',
            )

        return redirect('resumes:batch_detail', batch_id=batch.id)

    return render(request, 'resumes/bulk_upload.html', {
        'vacancies': vacancies,
        'selected_vacancy_id': request.GET.get('vacancy', ''),
    })


@recruiter_required()
def upload_history_view(request):
    status_filter = request.GET.get('status', 'ALL')
    base_qs = UploadBatch.objects.filter(company=request.active_company)
    raw_counts = dict(base_qs.values('status').annotate(c=Count('id')).values_list('status', 'c'))
    status_counts = {
        'ALL': sum(raw_counts.values()),
        BatchStatus.COMPLETED: raw_counts.get(BatchStatus.COMPLETED, 0),
        BatchStatus.PROCESSING: raw_counts.get(BatchStatus.PROCESSING, 0),
        BatchStatus.PENDING: raw_counts.get(BatchStatus.PENDING, 0),
        BatchStatus.PARTIAL: raw_counts.get(BatchStatus.PARTIAL, 0),
        BatchStatus.FAILED: raw_counts.get(BatchStatus.FAILED, 0),
    }

    batches = base_qs.select_related('vacancy', 'uploaded_by').order_by('-created_at')
    if status_filter and status_filter != 'ALL':
        batches = batches.filter(status=status_filter)

    paginator = Paginator(batches, 20)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'resumes/upload_history.html', {
        'batches': page_obj,
        'page_obj': page_obj,
        'status_filter': status_filter,
        'status_counts': status_counts,
    })


@recruiter_required()
def batch_detail_view(request, batch_id):
    batch = get_object_or_404(
        UploadBatch.objects.select_related('vacancy', 'uploaded_by'),
        pk=batch_id,
        company=request.active_company,
    )
    logs = batch.logs.select_related('candidate_profile', 'talent_pool_entry').all()
    stale_seconds = int(getattr(settings, 'SKILLMATCH_STALE_PROCESSING_SECONDS', 300))
    stale_cutoff = timezone.now() - timedelta(seconds=stale_seconds)

    pending_count = logs.filter(status=FileProcessingStatus.PENDING).count()
    processing_count = logs.filter(status=FileProcessingStatus.PROCESSING).count()
    retryable_failed_count = (
        logs.filter(status=FileProcessingStatus.FAILED)
        .exclude(stored_file='')
        .exclude(stored_file__isnull=True)
        .count()
    )
    stale_processing_count = (
        logs.filter(status=FileProcessingStatus.PROCESSING)
        .filter(
            Q(processing_started_at__lt=stale_cutoff)
            | Q(processing_started_at__isnull=True, created_at__lt=stale_cutoff)
        )
        .count()
    )

    return render(request, 'resumes/batch_detail.html', {
        'batch': batch,
        'logs': logs,
        'pending_count': pending_count,
        'processing_count': processing_count,
        'retryable_failed_count': retryable_failed_count,
        'stale_processing_count': stale_processing_count,
    })


@recruiter_required()
def batch_status_api_view(request, batch_id):
    batch = get_object_or_404(UploadBatch, pk=batch_id, company=request.active_company)
    pending_count = batch.logs.filter(status=FileProcessingStatus.PENDING).count()
    processing_count = batch.logs.filter(status=FileProcessingStatus.PROCESSING).count()
    return JsonResponse({
        'id': str(batch.id),
        'status': batch.status,
        'status_display': batch.get_status_display(),
        'total_files': batch.total_files,
        'processed_files': batch.processed_files,
        'successful_files': batch.successful_files,
        'failed_files': batch.failed_files,
        'manual_review_files': batch.manual_review_files,
        'pending_files': pending_count,
        'processing_files': processing_count,
        'progress_percent': batch.progress_percent,
        'dispatch_error': batch.dispatch_error,
    })


@recruiter_required()
@require_POST
def retry_single_resume_view(request, log_id):
    log = get_object_or_404(
        ResumeProcessingLog.objects.select_related('batch'),
        pk=log_id,
        company=request.active_company,
    )
    result = retry_single_failed_log(log)
    if result['error']:
        messages.error(request, result['error'])
    else:
        messages.success(
            request,
            f'Re-queued "{log.original_filename}" for background processing.',
        )
    return redirect('resumes:batch_detail', batch_id=log.batch_id)


@recruiter_required()
@require_POST
def retry_failed_batch_files_view(request, batch_id):
    batch = get_object_or_404(UploadBatch, pk=batch_id, company=request.active_company)
    result = retry_failed_logs_for_batch(batch)
    if result['error']:
        messages.error(request, result['error'])
    else:
        messages.success(
            request,
            f'Re-queued {result["queued"]} failed file(s) for background processing.',
        )
    return redirect('resumes:batch_detail', batch_id=batch.id)


@recruiter_required()
@require_POST
def retry_batch_dispatch_view(request, batch_id):
    batch = get_object_or_404(UploadBatch, pk=batch_id, company=request.active_company)
    result = dispatch_batch_tasks(batch)
    if result['error']:
        messages.error(request, result['error'])
    elif result['queued'] > 0:
        messages.success(
            request,
            f'Queued {result["queued"]} pending file(s) for background processing.',
        )
    else:
        messages.info(request, 'No pending files waiting for queue dispatch.')
    return redirect('resumes:batch_detail', batch_id=batch.id)


@recruiter_required()
@require_POST
def recover_stale_batch_view(request, batch_id):
    batch = get_object_or_404(UploadBatch, pk=batch_id, company=request.active_company)
    result = recover_stale_processing_logs(batch=batch, re_dispatch=True)
    if result['error']:
        messages.error(request, result['error'])
    elif result['recovered'] > 0 or result['exhausted'] > 0:
        messages.success(
            request,
            f'Recovered {result["recovered"]} stalled file(s) and marked {result["exhausted"]} exhausted file(s) as failed.',
        )
    else:
        messages.info(request, 'No stalled processing files found in this batch.')
    return redirect('resumes:batch_detail', batch_id=batch.id)
