from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count, Q
from django.shortcuts import render

from apps.accounts.models import ThemeChoice
from apps.applications.models import Application, ApplicationStatus
from apps.candidates.models import CandidateProfile, TalentPoolEntry
from apps.companies.permissions import get_active_company, get_active_membership
from apps.matching.services import score_candidate_for_vacancy
from apps.resumes.models import UploadBatch
from apps.vacancies.models import JobVacancy, VacancyStatus


def landing_view(request):
    published_count = JobVacancy.objects.filter(status=VacancyStatus.PUBLISHED).count()
    return render(request, 'core/landing.html', {
        'published_vacancies_count': published_count,
    })


@login_required
def dashboard_view(request):
    user = request.user
    if user.is_recruiter_side:
        company = get_active_company(user)
        membership = get_active_membership(user)
        vacancies = JobVacancy.objects.filter(company=company).annotate(
            application_count=Count('applications')
        )
        applications = (
            Application.objects.filter(company=company)
            .select_related('vacancy', 'candidate_profile', 'talent_pool_entry')
            .order_by('-compatibility_score', '-applied_at')
        )
        batches = UploadBatch.objects.filter(company=company).select_related('vacancy')[:5]
        pool_count = TalentPoolEntry.objects.filter(company=company).count()
        apps_total = applications.count()
        shortlisted_count = applications.filter(status=ApplicationStatus.SHORTLISTED).count()
        manual_review_count = applications.filter(needs_manual_review=True).count()
        avg_score = applications.aggregate(avg=Avg('compatibility_score'))['avg'] or 0

        stage_count_map = dict(
            Application.objects.filter(company=company)
            .order_by()
            .values('status')
            .annotate(c=Count('id'))
            .values_list('status', 'c')
        )
        pipeline_stages = []
        for status_val, status_label in ApplicationStatus.choices:
            if status_val == ApplicationStatus.WITHDRAWN and stage_count_map.get(status_val, 0) == 0:
                continue
            cnt = stage_count_map.get(status_val, 0)
            pct = int(round((cnt / apps_total) * 100)) if apps_total > 0 else 0
            pipeline_stages.append({
                'key': status_val,
                'label': status_label,
                'count': cnt,
                'pct': pct,
            })

        return render(request, 'dashboards/recruiter_dashboard.html', {
            'company': company,
            'membership': membership,
            'vacancies': vacancies[:6],
            'top_applications': applications[:8],
            'recent_batches': batches,
            'pipeline_stages': pipeline_stages,
            'stats': {
                'active_vacancies': vacancies.filter(status=VacancyStatus.PUBLISHED).count(),
                'total_vacancies': vacancies.count(),
                'talent_pool_count': pool_count,
                'applications_count': apps_total,
                'shortlisted_count': shortlisted_count,
                'manual_review_count': manual_review_count,
                'avg_score': round(float(avg_score), 1),
            },
        })

    # Candidate Dashboard
    from collections import Counter
    from pathlib import Path

    profile, _ = CandidateProfile.objects.get_or_create(
        user=user,
        defaults={'full_name': user.full_name, 'email': user.email},
    )
    unlinked_match = CandidateProfile.objects.filter(
        user__isnull=True, email__iexact=user.email, is_anonymized=False
    ).first()

    published_qs = (
        JobVacancy.objects.filter(status=VacancyStatus.PUBLISHED)
        .select_related('company')
        .prefetch_related('vacancy_skills__skill')
        .order_by('-published_at', '-created_at')
    )
    published_total_count = published_qs.count()
    published_vacancies = list(published_qs[:24])

    my_applications = (
        Application.objects.filter(candidate_profile=profile)
        .select_related('vacancy', 'company')
        .order_by('-applied_at')
    )
    applied_vacancy_ids = set(my_applications.values_list('vacancy_id', flat=True))
    profile_skills = list(profile.profile_skills.select_related('skill').order_by('skill__name'))

    missing_skill_counts: Counter[str] = Counter()
    recommended = []
    for vac in published_vacancies:
        match = score_candidate_for_vacancy(profile, vac)
        total_req = len(match.matched_skills) + len(match.missing_skills)
        skill_pct = int(round((len(match.matched_skills) / total_req) * 100)) if total_req > 0 else 100
        for missing_name in match.missing_skills:
            missing_skill_counts[missing_name] += 1
        recommended.append({
            'vacancy': vac,
            'match': match,
            'already_applied': vac.id in applied_vacancy_ids,
            'total_req': total_req,
            'matched_req_count': len(match.matched_skills),
            'skill_pct': skill_pct,
        })
    recommended.sort(key=lambda item: item['match'].overall_score, reverse=True)

    profile_checklist = [
        {'label': 'Full name', 'done': bool(profile.full_name.strip()), 'target': 'profile'},
        {'label': 'Verified email', 'done': bool(profile.email), 'target': 'profile'},
        {'label': 'Phone number', 'done': bool(profile.phone.strip()), 'target': 'profile'},
        {'label': 'Years of experience', 'done': profile.years_experience is not None, 'target': 'profile'},
        {'label': 'Highest education level', 'done': profile.education_level is not None, 'target': 'profile'},
        {'label': 'Resume PDF uploaded', 'done': bool(profile.resume_file), 'target': 'resume'},
        {'label': 'Skills added', 'done': len(profile_skills) > 0, 'target': 'profile'},
        {'label': 'Data processing consent', 'done': bool(profile.consent_given), 'target': 'profile'},
    ]
    checklist_done_count = sum(1 for item in profile_checklist if item['done'])

    app_stats = {
        'total': my_applications.count(),
        'active': my_applications.exclude(
            status__in=[ApplicationStatus.WITHDRAWN, ApplicationStatus.REJECTED]
        ).count(),
        'shortlisted': my_applications.filter(status=ApplicationStatus.SHORTLISTED).count(),
        'under_review': my_applications.filter(status=ApplicationStatus.UNDER_REVIEW).count(),
    }
    top_skill_gaps = [
        {'name': name, 'demand_count': cnt}
        for name, cnt in missing_skill_counts.most_common(6)
    ]
    resume_filename = Path(profile.resume_file.name).name if profile.resume_file else ''

    return render(request, 'dashboards/candidate_dashboard.html', {
        'profile': profile,
        'unlinked_match': unlinked_match,
        'recommended': recommended[:6],
        'my_applications': my_applications,
        'recent_applications': my_applications[:4],
        'completion_pct': profile.completion_percentage,
        'profile_checklist': profile_checklist,
        'checklist_done_count': checklist_done_count,
        'profile_skills': profile_skills,
        'app_stats': app_stats,
        'top_skill_gaps': top_skill_gaps,
        'published_total_count': published_total_count,
        'resume_filename': resume_filename,
    })


def settings_view(request):
    profile = None
    if request.user.is_authenticated and request.user.is_candidate:
        profile = CandidateProfile.objects.filter(user=request.user).first()

    return render(request, 'core/settings.html', {
        'themes': [
            {
                'key': ThemeChoice.SIGNATURE,
                'name': 'SkillMatch Signature',
                'description': 'Deep navy sidebar, royal purple primary actions, teal indicators, and crisp soft canvas.',
                'swatches': ['#171A50', '#5145D9', '#20BFAE', '#F4F5FC', '#FFFFFF'],
            },
            {
                'key': ThemeChoice.WARM_BEIGE,
                'name': 'Warm Beige',
                'description': 'Editorial parchment canvas with warm sand borders and espresso ink.',
                'swatches': ['#E8DDCB', '#C5B49B', '#8C7861', '#403A33'],
            },
            {
                'key': ThemeChoice.MIDNIGHT_DARK,
                'name': 'Midnight Dark',
                'description': 'Low-glare slate obsidian surfaces with luminous teal focus accents.',
                'swatches': ['#0F172A', '#1E293B', '#334155', '#2DD4BF'],
            },
            {
                'key': ThemeChoice.GRAPHITE_MINIMAL,
                'name': 'Graphite Minimal',
                'description': 'Neutral studio gray canvas with clean charcoal typography.',
                'swatches': ['#F1F2F3', '#D1D5DB', '#64748B', '#252A34'],
            },
        ],
        'candidate_profile': profile,
    })


def privacy_policy_view(request):
    return render(request, 'core/privacy.html')
