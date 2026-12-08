from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.applications.models import Application, ApplicationStatus
from apps.audit.models import AuditAction
from apps.audit.services import record_audit
from apps.candidates.models import CandidateProfile
from apps.companies.permissions import get_active_company, recruiter_required
from apps.matching.services import recalculate_applications_for_vacancy, score_candidate_for_vacancy
from .forms import VacancyForm
from .models import EducationLevel, EmploymentType, JobVacancy, VacancyStatus


def vacancy_list_view(request):
    query = (request.GET.get('q') or '').strip()

    if request.user.is_authenticated and request.user.is_recruiter_side:
        company = get_active_company(request.user)
        status_filter = request.GET.get('status', 'ALL')
        base_qs = JobVacancy.objects.filter(company=company)
        status_counts = {
            'ALL': base_qs.count(),
            VacancyStatus.PUBLISHED: base_qs.filter(status=VacancyStatus.PUBLISHED).count(),
            VacancyStatus.DRAFT: base_qs.filter(status=VacancyStatus.DRAFT).count(),
            VacancyStatus.CLOSED: base_qs.filter(status=VacancyStatus.CLOSED).count(),
        }
        vacancies = base_qs.prefetch_related('vacancy_skills__skill').annotate(
            app_count=Count('applications')
        )
        if query:
            vacancies = vacancies.filter(
                Q(title__icontains=query)
                | Q(department__icontains=query)
                | Q(location__icontains=query)
            )
        if status_filter and status_filter != 'ALL':
            vacancies = vacancies.filter(status=status_filter)

        paginator = Paginator(vacancies, 15)
        page_obj = paginator.get_page(request.GET.get('page'))
        return render(request, 'vacancies/list.html', {
            'vacancies': page_obj,
            'page_obj': page_obj,
            'is_recruiter_view': True,
            'query': query,
            'status_filter': status_filter,
            'status_choices': VacancyStatus.choices,
            'status_counts': status_counts,
        })

    # Candidate / Public view: published vacancies only
    employment_type = (request.GET.get('employment_type') or 'ALL').strip()
    location = (request.GET.get('location') or '').strip()
    experience = (request.GET.get('experience') or '').strip()
    education = (request.GET.get('education') or '').strip()
    skill_query = (request.GET.get('skill') or '').strip()
    sort = (request.GET.get('sort') or '').strip()

    vacancies = (
        JobVacancy.objects.filter(status=VacancyStatus.PUBLISHED)
        .select_related('company')
        .prefetch_related('vacancy_skills__skill')
        .order_by('-published_at', '-created_at')
    )
    if query:
        vacancies = vacancies.filter(
            Q(title__icontains=query)
            | Q(company__name__icontains=query)
            | Q(department__icontains=query)
            | Q(location__icontains=query)
            | Q(description__icontains=query)
            | Q(vacancy_skills__skill__name__icontains=query)
        ).distinct()

    valid_emp_types = {choice[0] for choice in EmploymentType.choices}
    if employment_type in valid_emp_types:
        vacancies = vacancies.filter(employment_type=employment_type)
    else:
        employment_type = 'ALL'

    if location:
        vacancies = vacancies.filter(location__icontains=location)

    if experience.isdigit():
        vacancies = vacancies.filter(min_experience_years__lte=int(experience))
    else:
        experience = ''

    if education.isdigit():
        vacancies = vacancies.filter(required_education_level__lte=int(education))
    else:
        education = ''

    if skill_query:
        vacancies = vacancies.filter(vacancy_skills__skill__name__icontains=skill_query).distinct()

    profile = None
    applied_ids = set()
    if request.user.is_authenticated and request.user.is_candidate:
        profile = CandidateProfile.objects.filter(user=request.user).first()
        if profile:
            applied_ids = set(
                Application.objects.filter(candidate_profile=profile).values_list('vacancy_id', flat=True)
            )

    items = []
    for vac in vacancies:
        match = score_candidate_for_vacancy(profile, vac) if profile else None
        matched_req_count = len(match.matched_skills) if match else 0
        total_req = (len(match.matched_skills) + len(match.missing_skills)) if match else 0
        skill_pct = int(round((matched_req_count / total_req) * 100)) if total_req > 0 else 100
        items.append({
            'vacancy': vac,
            'match': match,
            'already_applied': vac.id in applied_ids,
            'matched_req_count': matched_req_count,
            'total_req': total_req,
            'skill_pct': skill_pct,
        })

    if profile and sort == 'match':
        items.sort(key=lambda item: item['match'].overall_score if item['match'] else 0, reverse=True)
    else:
        sort = 'newest'

    paginator = Paginator(items, 10)
    page_obj = paginator.get_page(request.GET.get('page'))
    has_active_filters = bool(
        query
        or (employment_type and employment_type != 'ALL')
        or location
        or experience
        or education
        or skill_query
    )

    return render(request, 'vacancies/list.html', {
        'vacancy_items': page_obj,
        'page_obj': page_obj,
        'total_matching': len(items),
        'is_recruiter_view': False,
        'query': query,
        'employment_type': employment_type,
        'employment_choices': EmploymentType.choices,
        'location': location,
        'experience': experience,
        'education': education,
        'education_choices': EducationLevel.choices,
        'skill': skill_query,
        'sort': sort,
        'has_active_filters': has_active_filters,
        'is_candidate_user': bool(profile),
    })


def vacancy_detail_view(request, pk):
    if request.user.is_authenticated and request.user.is_recruiter_side:
        company = get_active_company(request.user)
        vacancy = get_object_or_404(
            JobVacancy.objects.prefetch_related('vacancy_skills__skill'),
            pk=pk,
            company=company,
        )
        apps_count = vacancy.applications.count()
        shortlisted_count = vacancy.applications.filter(status=ApplicationStatus.SHORTLISTED).count()
        manual_review_count = vacancy.applications.filter(needs_manual_review=True).count()
        top_candidates = (
            vacancy.applications.select_related('candidate_profile', 'talent_pool_entry')
            .order_by('-compatibility_score', '-applied_at')[:5]
        )
        return render(request, 'vacancies/detail.html', {
            'vacancy': vacancy,
            'is_recruiter_view': True,
            'apps_count': apps_count,
            'shortlisted_count': shortlisted_count,
            'manual_review_count': manual_review_count,
            'top_candidates': top_candidates,
        })

    vacancy_qs = JobVacancy.objects.select_related('company').prefetch_related('vacancy_skills__skill')
    vacancy = vacancy_qs.filter(pk=pk, status=VacancyStatus.PUBLISHED).first()
    if vacancy is None and request.user.is_authenticated and request.user.is_candidate:
        vacancy = vacancy_qs.filter(
            pk=pk,
            status=VacancyStatus.CLOSED,
            applications__candidate_profile__user=request.user,
        ).first()
    if vacancy is None:
        return get_object_or_404(vacancy_qs, pk=pk, status=VacancyStatus.PUBLISHED)

    match = None
    existing_app = None
    profile = None
    criterion_rows = []
    if request.user.is_authenticated and request.user.is_candidate:
        profile = CandidateProfile.objects.filter(user=request.user).first()
        if profile:
            match = score_candidate_for_vacancy(profile, vacancy)
            existing_app = Application.objects.filter(
                vacancy=vacancy, candidate_profile=profile
            ).first()
            criterion_rows = [
                {
                    'label': 'Required Skills',
                    'weight_pct': int(round(match.weights_used.get('required_skills', 0) * 100)),
                    'score': match.criterion_scores.get('required_skills'),
                    'detail': f"{len(match.matched_skills)}/{len(match.matched_skills) + len(match.missing_skills)} matched"
                    if match.criterion_scores.get('required_skills') is not None else 'Not configured',
                },
                {
                    'label': 'Relevant Experience',
                    'weight_pct': int(round(match.weights_used.get('experience', 0) * 100)),
                    'score': match.criterion_scores.get('experience'),
                    'detail': match.experience_comparison.get('status', ''),
                },
                {
                    'label': 'Education Alignment',
                    'weight_pct': int(round(match.weights_used.get('education', 0) * 100)),
                    'score': match.criterion_scores.get('education'),
                    'detail': match.education_match.get('status', ''),
                },
                {
                    'label': 'Preferred Skills',
                    'weight_pct': int(round(match.weights_used.get('preferred_skills', 0) * 100)),
                    'score': match.criterion_scores.get('preferred_skills'),
                    'detail': f"{len(match.matched_preferred_skills)}/{len(match.matched_preferred_skills) + len(match.missing_preferred_skills)} matched"
                    if match.criterion_scores.get('preferred_skills') is not None else 'Optional / redistributed',
                },
            ]

    return render(request, 'vacancies/detail.html', {
        'vacancy': vacancy,
        'is_recruiter_view': False,
        'match': match,
        'existing_app': existing_app,
        'candidate_profile': profile,
        'completion_pct': profile.completion_percentage if profile else 0,
        'criterion_rows': criterion_rows,
        'is_closed': vacancy.status == VacancyStatus.CLOSED,
    })


@recruiter_required()
def vacancy_create_view(request):
    form = VacancyForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        vacancy = form.save(commit=False)
        vacancy.company = request.active_company
        vacancy.created_by = request.user
        vacancy.status = VacancyStatus.DRAFT
        vacancy.save()
        form.save_skills(vacancy)
        messages.success(request, f'Vacancy "{vacancy.title}" saved as Draft.')
        return redirect('vacancies:detail', pk=vacancy.pk)
    return render(request, 'vacancies/form.html', {'form': form, 'is_edit': False})


def _vacancy_scoring_signature(vacancy: JobVacancy):
    return (
        int(vacancy.min_experience_years or 0),
        int(vacancy.required_education_level or 0),
        frozenset(vacancy.vacancy_skills.values_list('skill__slug', 'is_required')),
    )


@recruiter_required()
def vacancy_edit_view(request, pk):
    vacancy = get_object_or_404(JobVacancy, pk=pk, company=request.active_company)
    form = VacancyForm(request.POST or None, instance=vacancy)
    if request.method == 'POST' and form.is_valid():
        previous_signature = _vacancy_scoring_signature(vacancy)
        with transaction.atomic():
            vacancy = form.save()
            form.save_skills(vacancy)
            new_signature = _vacancy_scoring_signature(vacancy)
            if new_signature != previous_signature:
                recalculate_applications_for_vacancy(vacancy)
        # Re-check published constraint if already published
        if vacancy.status == VacancyStatus.PUBLISHED:
            try:
                vacancy.validate_publishable()
            except ValidationError as exc:
                vacancy.status = VacancyStatus.DRAFT
                vacancy.save(update_fields=['status'])
                messages.warning(request, f'Vacancy reverted to Draft: {exc.message}')
                return redirect('vacancies:detail', pk=vacancy.pk)
        messages.success(request, 'Vacancy updated.')
        return redirect('vacancies:detail', pk=vacancy.pk)
    return render(request, 'vacancies/form.html', {'form': form, 'vacancy': vacancy, 'is_edit': True})


@recruiter_required()
@require_POST
def vacancy_publish_view(request, pk):
    vacancy = get_object_or_404(JobVacancy, pk=pk, company=request.active_company)
    try:
        vacancy.validate_publishable()
    except ValidationError as exc:
        messages.error(request, exc.message)
        return redirect('vacancies:edit', pk=vacancy.pk)

    vacancy.status = VacancyStatus.PUBLISHED
    if not vacancy.published_at:
        vacancy.published_at = timezone.now()
    vacancy.save(update_fields=['status', 'published_at'])
    record_audit(
        action=AuditAction.VACANCY_PUBLISHED,
        target_type='JobVacancy',
        target_id=vacancy.pk,
        actor=request.user,
        company=request.active_company,
    )
    messages.success(request, f'"{vacancy.title}" is now published.')
    return redirect('vacancies:detail', pk=vacancy.pk)


@recruiter_required()
@require_POST
def vacancy_close_view(request, pk):
    vacancy = get_object_or_404(JobVacancy, pk=pk, company=request.active_company)
    vacancy.status = VacancyStatus.CLOSED
    vacancy.save(update_fields=['status'])
    messages.info(request, f'"{vacancy.title}" has been closed.')
    return redirect('vacancies:detail', pk=vacancy.pk)


@recruiter_required()
def vacancy_rankings_view(request, pk):
    vacancy = get_object_or_404(
        JobVacancy.objects.prefetch_related('vacancy_skills__skill'),
        pk=pk,
        company=request.active_company,
    )
    status_filter = request.GET.get('status', 'ALL')
    review_filter = request.GET.get('review', '')

    base_apps = Application.objects.filter(vacancy=vacancy, company=request.active_company)
    total_apps_count = base_apps.count()
    manual_review_count = base_apps.filter(needs_manual_review=True).count()
    shortlisted_count = base_apps.filter(status=ApplicationStatus.SHORTLISTED).count()

    applications = (
        base_apps
        .select_related('candidate_profile', 'talent_pool_entry')
        .order_by('-compatibility_score', '-applied_at')
    )
    if status_filter and status_filter != 'ALL':
        applications = applications.filter(status=status_filter)
    if review_filter == '1':
        applications = applications.filter(needs_manual_review=True)

    return render(request, 'vacancies/rankings.html', {
        'vacancy': vacancy,
        'applications': applications,
        'status_filter': status_filter,
        'review_filter': review_filter,
        'status_choices': ApplicationStatus.choices,
        'total_apps_count': total_apps_count,
        'manual_review_count': manual_review_count,
        'shortlisted_count': shortlisted_count,
    })


@recruiter_required()
def vacancy_compare_view(request, pk):
    vacancy = get_object_or_404(
        JobVacancy.objects.prefetch_related('vacancy_skills__skill'),
        pk=pk,
        company=request.active_company,
    )
    selected_ids = request.GET.getlist('app_id')[:4]
    applications = list(
        Application.objects.filter(
            pk__in=selected_ids,
            vacancy=vacancy,
            company=request.active_company,
        )
        .select_related('candidate_profile', 'talent_pool_entry')
        .order_by('-compatibility_score')
    )
    if len(applications) < 2:
        messages.warning(request, 'Select at least 2 candidates from the ranking table to compare.')
        return redirect('vacancies:rankings', pk=vacancy.pk)

    return render(request, 'vacancies/compare.html', {
        'vacancy': vacancy,
        'applications': applications,
    })
