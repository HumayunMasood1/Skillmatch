from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.models import AuditAction
from apps.audit.services import record_audit
from apps.candidates.models import (
    CandidateProfile,
    TalentPoolEntry,
    TalentPoolSource,
)
from apps.candidates.services import sync_pool_entry_skills
from apps.companies.permissions import candidate_required, recruiter_required
from apps.matching.services import score_candidate_for_vacancy
from apps.vacancies.models import JobVacancy, VacancyStatus
from .models import Application, ApplicationStatus, RECRUITER_ALLOWED_STATUSES


@candidate_required
@require_POST
def apply_to_vacancy_view(request, vacancy_id):
    vacancy = get_object_or_404(JobVacancy, pk=vacancy_id, status=VacancyStatus.PUBLISHED)
    profile, _ = CandidateProfile.objects.get_or_create(
        user=request.user,
        defaults={'full_name': request.user.full_name, 'email': request.user.email},
    )

    if Application.objects.filter(vacancy=vacancy, candidate_profile=profile).exists():
        messages.info(request, 'You have already applied for this vacancy.')
        return redirect('vacancies:detail', pk=vacancy.pk)

    with transaction.atomic():
        pool_entry, _ = TalentPoolEntry.objects.get_or_create(
            company=vacancy.company,
            candidate_profile=profile,
            defaults={
                'source': TalentPoolSource.DIRECT_APPLICATION,
                'needs_manual_review': profile.needs_manual_review,
            },
        )
        sync_pool_entry_skills(pool_entry, profile)

        match = score_candidate_for_vacancy(profile, vacancy, pool_entry=pool_entry)
        Application.objects.create(
            company=vacancy.company,
            vacancy=vacancy,
            candidate_profile=profile,
            talent_pool_entry=pool_entry,
            status=ApplicationStatus.NEW,
            compatibility_score=match.overall_score,
            score_breakdown_json=match.to_dict(),
            matched_skills_json=match.matched_skills,
            missing_skills_json=match.missing_skills,
            needs_manual_review=match.needs_manual_review,
        )

    messages.success(request, f'Application submitted to {vacancy.company.name} for {vacancy.title}.')
    return redirect('applications:candidate_list')


@candidate_required
@require_POST
def withdraw_application_view(request, app_id):
    application = get_object_or_404(
        Application.objects.select_related('candidate_profile', 'vacancy'),
        pk=app_id,
    )
    if application.candidate_profile.user_id != request.user.id:
        raise PermissionDenied('You may only withdraw your own application.')

    application.status = ApplicationStatus.WITHDRAWN
    application.save(update_fields=['status', 'updated_at'])
    record_audit(
        action=AuditAction.APPLICATION_STATUS_CHANGED,
        target_type='Application',
        target_id=application.pk,
        actor=request.user,
        company=application.company,
        metadata={'new_status': ApplicationStatus.WITHDRAWN},
    )
    messages.info(request, f'Application for "{application.vacancy.title}" withdrawn.')
    return redirect('applications:candidate_list')


@recruiter_required()
@require_POST
def update_application_status_view(request, app_id):
    application = get_object_or_404(
        Application.objects.select_related('vacancy', 'candidate_profile'),
        pk=app_id,
        company=request.active_company,
    )
    new_status = request.POST.get('status')
    if new_status == ApplicationStatus.WITHDRAWN:
        raise PermissionDenied('WITHDRAWN status is restricted to candidates only.')
    if new_status not in RECRUITER_ALLOWED_STATUSES:
        messages.error(request, 'Invalid recruitment pipeline status.')
        return redirect('vacancies:rankings', pk=application.vacancy_id)

    previous = application.status
    application.status = new_status
    application.save(update_fields=['status', 'updated_at'])

    audit_action = (
        AuditAction.CANDIDATE_SHORTLISTED
        if new_status == ApplicationStatus.SHORTLISTED
        else AuditAction.APPLICATION_STATUS_CHANGED
    )
    record_audit(
        action=audit_action,
        target_type='Application',
        target_id=application.pk,
        actor=request.user,
        company=request.active_company,
        metadata={'from_status': previous, 'to_status': new_status},
    )
    messages.success(request, f'Application moved to {application.get_status_display()}.')
    return redirect(request.POST.get('next') or 'applications:recruiter_pipeline')


@recruiter_required()
def recruiter_pipeline_view(request):
    status_filter = request.GET.get('status', 'ALL')
    query = (request.GET.get('q') or '').strip()

    base_qs = Application.objects.filter(company=request.active_company)
    raw_counts = dict(base_qs.values('status').annotate(c=Count('id')).values_list('status', 'c'))
    stage_counts = {'ALL': sum(raw_counts.values())}
    for val, _label in ApplicationStatus.choices:
        stage_counts[val] = raw_counts.get(val, 0)

    apps = (
        base_qs
        .select_related('vacancy', 'candidate_profile', 'talent_pool_entry')
        .order_by('-compatibility_score', '-applied_at')
    )
    if status_filter and status_filter != 'ALL':
        apps = apps.filter(status=status_filter)
    if query:
        apps = apps.filter(
            Q(candidate_profile__full_name__icontains=query)
            | Q(candidate_profile__email__icontains=query)
            | Q(vacancy__title__icontains=query)
        )

    paginator = Paginator(apps, 30)
    page_obj = paginator.get_page(request.GET.get('page'))

    stage_tabs = [
        {
            'val': val,
            'label': label,
            'count': stage_counts.get(val, 0),
        }
        for val, label in ApplicationStatus.choices
    ]

    return render(request, 'applications/recruiter_pipeline.html', {
        'applications': page_obj,
        'page_obj': page_obj,
        'query': query,
        'status_filter': status_filter,
        'status_counts': stage_counts,
        'stage_tabs': stage_tabs,
        'status_choices': ApplicationStatus.choices,
        'recruiter_status_choices': [
            (c[0], c[1]) for c in ApplicationStatus.choices if c[0] != ApplicationStatus.WITHDRAWN
        ],
    })


@candidate_required
def candidate_applications_view(request):
    profile = CandidateProfile.objects.filter(user=request.user).first()
    status_filter = (request.GET.get('status') or 'ALL').strip()
    query = (request.GET.get('q') or '').strip()

    apps_qs = Application.objects.none()
    stage_counts = {'ALL': 0}
    for val, _label in ApplicationStatus.choices:
        stage_counts[val] = 0

    if profile:
        base_qs = (
            Application.objects.filter(candidate_profile=profile)
            .select_related('vacancy', 'company')
            .order_by('-applied_at')
        )
        raw_counts = dict(base_qs.order_by().values('status').annotate(c=Count('id')).values_list('status', 'c'))
        stage_counts['ALL'] = sum(raw_counts.values())
        for val, _label in ApplicationStatus.choices:
            stage_counts[val] = raw_counts.get(val, 0)

        apps_qs = base_qs
        if status_filter and status_filter != 'ALL':
            apps_qs = apps_qs.filter(status=status_filter)
        if query:
            apps_qs = apps_qs.filter(
                Q(vacancy__title__icontains=query)
                | Q(company__name__icontains=query)
                | Q(vacancy__location__icontains=query)
            )

    stage_tabs = [
        {'val': val, 'label': label, 'count': stage_counts.get(val, 0)}
        for val, label in ApplicationStatus.choices
    ]

    progress_order = {
        ApplicationStatus.NEW: 1,
        ApplicationStatus.UNDER_REVIEW: 2,
        ApplicationStatus.SHORTLISTED: 3,
        ApplicationStatus.HIRED: 4,
    }
    applications = []
    for app in apps_qs:
        applications.append({
            'app': app,
            'step_index': progress_order.get(app.status, 0),
            'is_terminal_negative': app.status in (ApplicationStatus.REJECTED, ApplicationStatus.WITHDRAWN),
            'can_withdraw': app.status not in (ApplicationStatus.WITHDRAWN, ApplicationStatus.HIRED),
        })

    active_count = (
        stage_counts.get(ApplicationStatus.NEW, 0)
        + stage_counts.get(ApplicationStatus.UNDER_REVIEW, 0)
        + stage_counts.get(ApplicationStatus.SHORTLISTED, 0)
    )

    return render(request, 'applications/candidate_applications.html', {
        'applications': applications,
        'status_filter': status_filter,
        'query': query,
        'status_counts': stage_counts,
        'stage_tabs': stage_tabs,
        'active_count': active_count,
        'shortlisted_count': stage_counts.get(ApplicationStatus.SHORTLISTED, 0),
        'hired_count': stage_counts.get(ApplicationStatus.HIRED, 0),
    })
