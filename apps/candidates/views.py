from decimal import Decimal
import secrets
from datetime import timedelta
from pathlib import Path

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from apps.applications.models import Application
from apps.applications.services import assign_pool_entry_to_vacancy
from apps.audit.models import AuditAction
from apps.audit.services import record_audit
from apps.companies.permissions import candidate_required, get_active_company, recruiter_required
from apps.matching.services import score_candidate_for_vacancy
from apps.resumes.parser import ResumeParseError, parse_resume_pdf_bytes
from apps.resumes.validators import MAX_FILE_BYTES, compute_sha256, is_pdf_magic_header
from apps.vacancies.models import EducationLevel, JobVacancy, Skill, VacancyStatus
from .models import (
    CandidateProfile,
    PoolEntrySkill,
    ProfileSkill,
    SkillSource,
    TalentPoolEntry,
    TalentPoolSource,
)
from .services import sync_pool_entries_for_profile


def _get_or_create_candidate_profile(user):
    profile, _ = CandidateProfile.objects.get_or_create(
        user=user,
        defaults={'full_name': user.full_name, 'email': user.email},
    )
    return profile


def _build_profile_completion_items(profile: CandidateProfile):
    return [
        {'label': 'Full name', 'done': bool(profile.full_name.strip()), 'hint': 'Used on direct applications'},
        {'label': 'Email address', 'done': bool(profile.email), 'hint': 'Account contact email'},
        {'label': 'Phone number', 'done': bool(profile.phone.strip()), 'hint': 'Recruiter outreach contact'},
        {'label': 'Years of experience', 'done': profile.years_experience is not None, 'hint': '25% matching weight'},
        {'label': 'Education level', 'done': profile.education_level is not None, 'hint': '15% matching weight'},
        {'label': 'Resume PDF uploaded', 'done': bool(profile.resume_file), 'hint': 'Deterministic PyMuPDF parsing'},
        {'label': 'Skills added', 'done': profile.profile_skills.exists(), 'hint': '50% required + 10% preferred weight'},
        {'label': 'Data consent', 'done': bool(profile.consent_given), 'hint': '12-month retention policy'},
    ]


def _build_resume_meta(profile: CandidateProfile):
    if not profile.resume_file:
        return None
    size_bytes = None
    try:
        size_bytes = profile.resume_file.size
    except OSError:
        size_bytes = None
    size_kb = round(size_bytes / 1024, 1) if size_bytes is not None else None
    parsed = profile.parsed_data_json if isinstance(profile.parsed_data_json, dict) else {}
    return {
        'filename': Path(profile.resume_file.name).name,
        'size_kb': size_kb,
        'sha256_short': profile.resume_sha256[:12] if profile.resume_sha256 else '',
        'parsed_skills': parsed.get('skills') or [],
        'parsed_years': parsed.get('years_experience'),
        'parsed_education_level': parsed.get('education_level'),
        'parsed_email': parsed.get('email') or '',
        'parsed_phone': parsed.get('phone') or '',
        'parsed_flags': profile.review_flags or parsed.get('review_flags') or [],
        'education_summary': parsed.get('education_summary') or '',
        'experience_summary': parsed.get('experience_summary') or '',
        'projects_summary': parsed.get('projects_summary') or '',
    }


def _apply_uploaded_resume_pdf(request, profile: CandidateProfile, uploaded_pdf):
    if not uploaded_pdf.name.lower().endswith('.pdf'):
        messages.error(request, 'Only .pdf resume files are supported.')
        return False, set()
    if uploaded_pdf.size > MAX_FILE_BYTES:
        messages.error(request, 'Resume PDF exceeds the 5 MB file limit.')
        return False, set()

    pdf_bytes = uploaded_pdf.read()
    if not is_pdf_magic_header(pdf_bytes):
        messages.error(request, 'Uploaded file is not a valid PDF document.')
        return False, set()

    uploaded_pdf.seek(0)
    profile.resume_file = uploaded_pdf
    profile.resume_sha256 = compute_sha256(pdf_bytes)

    parsed_skill_slugs: set[str] = set()
    try:
        catalog = list(Skill.objects.values_list('name', flat=True))
        parsed = parse_resume_pdf_bytes(pdf_bytes, extra_skill_names=catalog)
        profile.parsed_data_json = parsed.to_dict()
        profile.needs_manual_review = parsed.needs_manual_review
        profile.review_flags = parsed.review_flags

        # Fill missing fields from parsed data without overwriting explicit user edits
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

        for sname in parsed.skills:
            slug = slugify(sname) or 'skill'
            parsed_skill_slugs.add(slug)
            skill, _ = Skill.objects.get_or_create(
                slug=slug,
                defaults={'name': sname},
            )
            ProfileSkill.objects.get_or_create(
                profile=profile,
                skill=skill,
                defaults={'source': SkillSource.PARSED},
            )
        messages.success(
            request,
            f'Resume parsed via PyMuPDF: extracted {len(parsed.skills)} skill(s).',
        )
    except ResumeParseError as exc:
        profile.needs_manual_review = True
        profile.review_flags = [exc.code.lower()]
        messages.warning(request, f'Resume saved, but automatic parsing flagged: {exc}')

    return True, parsed_skill_slugs


def _recalculate_candidate_applications(profile: CandidateProfile, previous_skill_slugs: set[str]) -> None:
    """Sync non-verified talent pool skill snapshots and recompute scores while preserving pipeline statuses."""
    sync_pool_entries_for_profile(profile, previous_skill_slugs=previous_skill_slugs)
    for app in Application.objects.filter(candidate_profile=profile).select_related('vacancy', 'talent_pool_entry'):
        match = score_candidate_for_vacancy(profile, app.vacancy, pool_entry=app.talent_pool_entry)
        app.compatibility_score = match.overall_score
        app.score_breakdown_json = match.to_dict()
        app.matched_skills_json = match.matched_skills
        app.missing_skills_json = match.missing_skills
        app.needs_manual_review = match.needs_manual_review
        app.save(update_fields=[
            'compatibility_score', 'score_breakdown_json',
            'matched_skills_json', 'missing_skills_json', 'needs_manual_review',
        ])


@candidate_required
def candidate_profile_edit_view(request):
    profile = _get_or_create_candidate_profile(request.user)

    if request.method == 'POST':
        profile.full_name = (request.POST.get('full_name') or profile.full_name).strip()[:180]
        profile.phone = (request.POST.get('phone') or '').strip()[:40]
        profile.headline = (request.POST.get('headline') or '').strip()[:200]

        years_raw = (request.POST.get('years_experience') or '').strip()
        if years_raw != '':
            try:
                profile.years_experience = max(0.0, min(60.0, float(years_raw)))
            except ValueError:
                messages.warning(request, 'Invalid years of experience value ignored.')
        else:
            profile.years_experience = None

        edu_raw = (request.POST.get('education_level') or '').strip()
        if edu_raw != '':
            try:
                profile.education_level = int(edu_raw)
            except ValueError:
                pass
        else:
            profile.education_level = None

        profile.education_summary = (request.POST.get('education_summary') or '').strip()
        profile.experience_summary = (request.POST.get('experience_summary') or '').strip()
        profile.projects_summary = (request.POST.get('projects_summary') or '').strip()

        new_consent = request.POST.get('consent_given') == 'on'
        if new_consent != profile.consent_given:
            profile.consent_given = new_consent
            profile.consent_updated_at = timezone.now()
            record_audit(
                action=AuditAction.CONSENT_UPDATED,
                target_type='CandidateProfile',
                target_id=profile.pk,
                actor=request.user,
                metadata={'consent_given': new_consent},
            )

        previous_skill_slugs = set(profile.profile_skills.values_list('skill__slug', flat=True))
        parsed_skill_slugs: set[str] = set()
        uploaded_pdf = request.FILES.get('resume_file')
        if uploaded_pdf:
            ok, parsed_skill_slugs = _apply_uploaded_resume_pdf(request, profile, uploaded_pdf)
            if not ok:
                return redirect('candidates:profile_edit')

        # Update self-reported skills CSV while preserving newly extracted PDF skills
        skills_csv = request.POST.get('skills_csv')
        if skills_csv is not None:
            names = [Skill.normalize_name(s) for s in skills_csv.split(',') if s.strip()]
            keep_slugs = set(parsed_skill_slugs)
            for name in names:
                slug = slugify(name) or 'skill'
                keep_slugs.add(slug)
                skill, _ = Skill.objects.get_or_create(slug=slug, defaults={'name': name})
                ProfileSkill.objects.get_or_create(
                    profile=profile,
                    skill=skill,
                    defaults={'source': SkillSource.SELF_REPORTED},
                )
            if skills_csv.strip() or not uploaded_pdf:
                profile.profile_skills.exclude(skill__slug__in=keep_slugs).delete()

        profile.last_activity_at = timezone.now()
        profile.save()

        _recalculate_candidate_applications(profile, previous_skill_slugs)

        messages.success(request, 'Candidate profile updated.')
        return redirect('candidates:profile_edit')

    profile_skills = list(profile.profile_skills.select_related('skill').order_by('skill__name'))
    completion_items = _build_profile_completion_items(profile)
    skill_suggestions = list(Skill.objects.values_list('name', flat=True)[:24])

    return render(request, 'candidates/profile_edit.html', {
        'profile': profile,
        'skills_csv': ', '.join(profile.skill_names),
        'profile_skills': profile_skills,
        'education_choices': EducationLevel.choices,
        'completion_pct': profile.completion_percentage,
        'completion_items': completion_items,
        'completion_done_count': sum(1 for item in completion_items if item['done']),
        'resume_meta': _build_resume_meta(profile),
        'max_file_mb': MAX_FILE_BYTES // (1024 * 1024),
        'skill_suggestions': skill_suggestions,
    })


@candidate_required
def candidate_resume_manage_view(request):
    profile = _get_or_create_candidate_profile(request.user)

    if request.method == 'POST':
        uploaded_pdf = request.FILES.get('resume_file')
        if not uploaded_pdf:
            messages.error(request, 'Please select a PDF resume file to upload.')
            return redirect('candidates:resume_manage')

        previous_skill_slugs = set(profile.profile_skills.values_list('skill__slug', flat=True))
        ok, _ = _apply_uploaded_resume_pdf(request, profile, uploaded_pdf)
        if not ok:
            return redirect('candidates:resume_manage')

        profile.last_activity_at = timezone.now()
        profile.save()
        _recalculate_candidate_applications(profile, previous_skill_slugs)
        return redirect('candidates:resume_manage')

    profile_skills = list(profile.profile_skills.select_related('skill').order_by('skill__name'))
    return render(request, 'candidates/resume_manage.html', {
        'profile': profile,
        'resume_meta': _build_resume_meta(profile),
        'profile_skills': profile_skills,
        'max_file_mb': MAX_FILE_BYTES // (1024 * 1024),
        'completion_pct': profile.completion_percentage,
    })


@candidate_required
def candidate_skill_insights_view(request):
    from collections import defaultdict

    profile = _get_or_create_candidate_profile(request.user)
    profile_skills = list(profile.profile_skills.select_related('skill').order_by('skill__name'))

    published_vacancies = list(
        JobVacancy.objects.filter(status=VacancyStatus.PUBLISHED)
        .select_related('company')
        .prefetch_related('vacancy_skills__skill')
        .order_by('-published_at', '-created_at')[:30]
    )

    matched_req_map: dict[str, list[JobVacancy]] = defaultdict(list)
    missing_req_map: dict[str, list[JobVacancy]] = defaultdict(list)
    matched_pref_map: dict[str, list[JobVacancy]] = defaultdict(list)
    missing_pref_map: dict[str, list[JobVacancy]] = defaultdict(list)

    exp_meets = 0
    exp_below = 0
    exp_missing = 0
    exp_not_req = 0
    edu_full = 0
    edu_partial = 0
    edu_below = 0
    edu_missing = 0
    edu_not_req = 0

    vacancy_analyses = []
    for vac in published_vacancies:
        match = score_candidate_for_vacancy(profile, vac)
        vacancy_analyses.append({'vacancy': vac, 'match': match})
        for s in match.matched_skills:
            matched_req_map[s].append(vac)
        for s in match.missing_skills:
            missing_req_map[s].append(vac)
        for s in match.matched_preferred_skills:
            matched_pref_map[s].append(vac)
        for s in match.missing_preferred_skills:
            missing_pref_map[s].append(vac)

        exp_cmp = match.experience_comparison
        if not exp_cmp.get('applicable'):
            exp_not_req += 1
        elif exp_cmp.get('candidate_years') is None:
            exp_missing += 1
        elif (exp_cmp.get('score') or 0) >= 100:
            exp_meets += 1
        else:
            exp_below += 1

        edu_cmp = match.education_match
        if not edu_cmp.get('applicable'):
            edu_not_req += 1
        elif edu_cmp.get('candidate_level') is None:
            edu_missing += 1
        elif (edu_cmp.get('score') or 0) >= 100:
            edu_full += 1
        elif (edu_cmp.get('score') or 0) >= 50:
            edu_partial += 1
        else:
            edu_below += 1

    vacancy_analyses.sort(key=lambda item: item['match'].overall_score, reverse=True)

    missing_required_ranked = [
        {
            'name': name,
            'count': len(vacs),
            'vacancies': vacs[:3],
            'reason': f'Required criterion (50% category weight) across {len(vacs)} open role(s).',
        }
        for name, vacs in sorted(missing_req_map.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]
    matched_required_ranked = [
        {'name': name, 'count': len(vacs)}
        for name, vacs in sorted(matched_req_map.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]
    missing_preferred_ranked = [
        {
            'name': name,
            'count': len(vacs),
            'vacancies': vacs[:3],
            'reason': f'Preferred criterion (10% category weight) across {len(vacs)} open role(s).',
        }
        for name, vacs in sorted(missing_pref_map.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]
    matched_preferred_ranked = [
        {'name': name, 'count': len(vacs)}
        for name, vacs in sorted(matched_pref_map.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]

    applications = (
        Application.objects.filter(candidate_profile=profile)
        .select_related('vacancy', 'company')
        .order_by('-applied_at')[:8]
    )

    return render(request, 'candidates/skill_insights.html', {
        'profile': profile,
        'profile_skills': profile_skills,
        'published_count': len(published_vacancies),
        'matched_required_ranked': matched_required_ranked,
        'missing_required_ranked': missing_required_ranked,
        'matched_preferred_ranked': matched_preferred_ranked,
        'missing_preferred_ranked': missing_preferred_ranked,
        'vacancy_analyses': vacancy_analyses[:6],
        'applications': applications,
        'alignment_summary': {
            'exp_meets': exp_meets,
            'exp_below': exp_below,
            'exp_missing': exp_missing,
            'exp_not_req': exp_not_req,
            'edu_full': edu_full,
            'edu_partial': edu_partial,
            'edu_below': edu_below,
            'edu_missing': edu_missing,
            'edu_not_req': edu_not_req,
        },
        'completion_pct': profile.completion_percentage,
    })


@candidate_required
def link_existing_profile_view(request):
    """Verify ownership of an unlinked HR-uploaded CandidateProfile matching the user's email."""
    unlinked = CandidateProfile.objects.filter(
        user__isnull=True,
        email__iexact=request.user.email,
        is_anonymized=False,
    ).first()

    demo_code = None
    if request.method == 'POST':
        action = request.POST.get('action')
        if not unlinked:
            messages.info(request, 'No unlinked profile found for your verified email address.')
            return redirect('core:dashboard')

        if action == 'request_code':
            code = f'{secrets.randbelow(900000) + 100000}'
            unlinked.link_verification_code = code
            unlinked.link_verification_expires_at = timezone.now() + timedelta(minutes=15)
            unlinked.save(update_fields=['link_verification_code', 'link_verification_expires_at'])
            demo_code = code
            messages.info(
                request,
                'Verification code generated. Enter the 6-digit code below to claim your profile.',
            )
        elif action == 'verify_code':
            submitted = (request.POST.get('verification_code') or '').strip()
            if (
                unlinked.link_verification_code
                and unlinked.link_verification_expires_at
                and timezone.now() <= unlinked.link_verification_expires_at
                and secrets.compare_digest(submitted, unlinked.link_verification_code)
            ):
                with transaction.atomic():
                    # Remove empty auto-created shell profile if one exists without applications
                    current = CandidateProfile.objects.filter(user=request.user).first()
                    if current and current.pk != unlinked.pk:
                        if not current.applications.exists():
                            current.delete()
                        else:
                            # Migrate applications if needed
                            current.user = None
                            current.save(update_fields=['user'])

                    unlinked.user = request.user
                    unlinked.link_verification_code = ''
                    unlinked.link_verification_expires_at = None
                    unlinked.consent_given = True
                    unlinked.consent_updated_at = timezone.now()
                    unlinked.save()

                    record_audit(
                        action=AuditAction.PROFILE_LINKED,
                        target_type='CandidateProfile',
                        target_id=unlinked.pk,
                        actor=request.user,
                    )
                messages.success(request, 'Existing candidate profile verified and linked to your account.')
                return redirect('candidates:profile_edit')
            else:
                messages.error(request, 'Invalid or expired verification code.')

    return render(request, 'candidates/link_profile.html', {
        'unlinked': unlinked,
        'demo_code': demo_code,
    })


@recruiter_required()
def talent_pool_list_view(request):
    query = (request.GET.get('q') or '').strip()
    review_only = request.GET.get('review', '')
    source_filter = request.GET.get('source', 'ALL')

    base_qs = TalentPoolEntry.objects.filter(company=request.active_company)
    total_pool_count = base_qs.count()
    manual_review_count = base_qs.filter(
        Q(needs_manual_review=True)
        | Q(review_verified=False, candidate_profile__needs_manual_review=True)
    ).count()

    entries = (
        base_qs
        .select_related('candidate_profile')
        .prefetch_related('pool_skills__skill', 'candidate_profile__profile_skills__skill')
        .order_by('-updated_at')
    )
    if query:
        entries = entries.filter(
            Q(candidate_profile__full_name__icontains=query)
            | Q(candidate_profile__email__icontains=query)
            | Q(pool_skills__skill__name__icontains=query)
            | Q(skills_verified=False, candidate_profile__profile_skills__skill__name__icontains=query)
        ).distinct()
    if review_only == '1':
        entries = entries.filter(
            Q(needs_manual_review=True)
            | Q(review_verified=False, candidate_profile__needs_manual_review=True)
        )
    if source_filter and source_filter != 'ALL':
        entries = entries.filter(source=source_filter)

    paginator = Paginator(entries, 20)
    page_obj = paginator.get_page(request.GET.get('page'))
    assignable_vacancies = (
        JobVacancy.objects.filter(company=request.active_company)
        .exclude(status=VacancyStatus.CLOSED)
        .order_by('-created_at')
    )

    return render(request, 'candidates/talent_pool.html', {
        'entries': page_obj,
        'page_obj': page_obj,
        'query': query,
        'review_only': review_only,
        'source_filter': source_filter,
        'source_choices': TalentPoolSource.choices,
        'total_pool_count': total_pool_count,
        'manual_review_count': manual_review_count,
        'assignable_vacancies': assignable_vacancies,
    })


@recruiter_required()
def recruiter_candidate_detail_view(request, pool_entry_id):
    pool_entry = get_object_or_404(
        TalentPoolEntry.objects.select_related('candidate_profile', 'company').prefetch_related(
            'pool_skills__skill', 'candidate_profile__profile_skills__skill'
        ),
        pk=pool_entry_id,
        company=request.active_company,
    )
    profile = pool_entry.candidate_profile

    if request.method == 'POST':
        pool_entry.internal_notes = (request.POST.get('internal_notes') or '').strip()
        rating_raw = (request.POST.get('recruiter_rating') or '').strip()
        if rating_raw:
            try:
                pool_entry.recruiter_rating = max(1, min(5, int(rating_raw)))
            except ValueError:
                pass
        else:
            pool_entry.recruiter_rating = None

        # Company-isolated manual review verification of experience, education, and skills
        if 'verified_years_experience' in request.POST:
            years_raw = (request.POST.get('verified_years_experience') or '').strip()
            if years_raw != '':
                try:
                    clamped_years = round(max(0.0, min(60.0, float(years_raw))), 1)
                    pool_entry.verified_years_experience = Decimal(str(clamped_years))
                except ValueError:
                    pass
            else:
                pool_entry.verified_years_experience = None

        if 'verified_education_level' in request.POST:
            edu_raw = (request.POST.get('verified_education_level') or '').strip()
            if edu_raw != '':
                try:
                    pool_entry.verified_education_level = int(edu_raw)
                except ValueError:
                    pass
            else:
                pool_entry.verified_education_level = None

        verified_skills_csv = request.POST.get('verified_skills_csv')
        if verified_skills_csv is not None:
            names = [Skill.normalize_name(s) for s in verified_skills_csv.split(',') if s.strip()]
            keep_slugs = set()
            for name in names:
                slug = slugify(name) or 'skill'
                keep_slugs.add(slug)
                skill, _ = Skill.objects.get_or_create(slug=slug, defaults={'name': name})
                pes, created = PoolEntrySkill.objects.get_or_create(
                    pool_entry=pool_entry,
                    skill=skill,
                    defaults={'source': SkillSource.RECRUITER_VERIFIED},
                )
                if not created and pes.source != SkillSource.RECRUITER_VERIFIED:
                    pes.source = SkillSource.RECRUITER_VERIFIED
                    pes.save(update_fields=['source'])
            pool_entry.pool_skills.exclude(skill__slug__in=keep_slugs).delete()
            pool_entry.skills_verified = True

        if request.POST.get('mark_reviewed') == 'on':
            pool_entry.needs_manual_review = False
            pool_entry.review_verified = True

        pool_entry.save()

        # Re-fetch pool_entry cleanly so prefetch_related cache does not hide newly verified PoolEntrySkill rows
        pool_entry = TalentPoolEntry.objects.select_related('candidate_profile', 'company').get(pk=pool_entry.pk)

        # Recalculate scores for this company's applications using updated verified attributes
        for app in Application.objects.filter(
            company=request.active_company, candidate_profile=profile
        ).select_related('vacancy'):
            match = score_candidate_for_vacancy(profile, app.vacancy, pool_entry=pool_entry)
            app.compatibility_score = match.overall_score
            app.score_breakdown_json = match.to_dict()
            app.matched_skills_json = match.matched_skills
            app.missing_skills_json = match.missing_skills
            app.needs_manual_review = match.needs_manual_review
            app.save(update_fields=[
                'compatibility_score', 'score_breakdown_json',
                'matched_skills_json', 'missing_skills_json', 'needs_manual_review',
            ])

        messages.success(request, 'Recruiter review, verified attributes, and internal notes saved.')
        return redirect('candidates:recruiter_detail', pool_entry_id=pool_entry.pk)

    record_audit(
        action=AuditAction.PROFILE_VIEWED,
        target_type='TalentPoolEntry',
        target_id=pool_entry.pk,
        actor=request.user,
        company=request.active_company,
    )

    applications = Application.objects.filter(
        company=request.active_company,
        candidate_profile=profile,
    ).select_related('vacancy')

    if pool_entry.skills_verified:
        skills = list(pool_entry.pool_skills.select_related('skill').all())
    else:
        verified_pool_skills = list(
            pool_entry.pool_skills.filter(source=SkillSource.RECRUITER_VERIFIED).select_related('skill')
        )
        seen_skill_ids = {s.skill_id for s in verified_pool_skills}
        profile_skills = [
            ps for ps in profile.profile_skills.select_related('skill').all()
            if ps.skill_id not in seen_skill_ids
        ]
        skills = verified_pool_skills + profile_skills

    assignable_vacancies = (
        JobVacancy.objects.filter(company=request.active_company)
        .exclude(status=VacancyStatus.CLOSED)
        .order_by('-created_at')
    )
    assigned_vacancy_ids = set(applications.values_list('vacancy_id', flat=True))

    return render(request, 'candidates/recruiter_candidate_detail.html', {
        'pool_entry': pool_entry,
        'profile': profile,
        'applications': applications,
        'assignable_vacancies': assignable_vacancies,
        'assigned_vacancy_ids': assigned_vacancy_ids,
        'skills': skills,
        'skills_csv': ', '.join(s.skill.name for s in skills),
        'education_choices': EducationLevel.choices,
    })


@recruiter_required()
@require_POST
def assign_pool_candidate_to_vacancy_view(request, pool_entry_id):
    pool_entry = get_object_or_404(
        TalentPoolEntry.objects.select_related('candidate_profile', 'company'),
        pk=pool_entry_id,
        company=request.active_company,
    )
    vacancy_id_raw = (request.POST.get('vacancy_id') or '').strip()
    if not vacancy_id_raw or not vacancy_id_raw.isdigit():
        messages.error(request, 'Please select a valid vacancy to assign this candidate.')
        return redirect('candidates:recruiter_detail', pool_entry_id=pool_entry.pk)

    vacancy = get_object_or_404(
        JobVacancy,
        pk=int(vacancy_id_raw),
        company=request.active_company,
    )

    try:
        application = assign_pool_entry_to_vacancy(pool_entry, vacancy, actor=request.user)
    except (ValidationError, IntegrityError) as exc:
        msg = exc.message if hasattr(exc, 'message') else 'Candidate could not be assigned to this vacancy.'
        messages.warning(request, msg)
        return redirect('candidates:recruiter_detail', pool_entry_id=pool_entry.pk)

    messages.success(
        request,
        f'Candidate assigned to "{vacancy.title}" ({application.compatibility_score}% compatibility).',
    )
    return redirect('candidates:recruiter_detail', pool_entry_id=pool_entry.pk)


def download_resume_view(request, profile_id):
    if not request.user.is_authenticated:
        return redirect('accounts:login')

    profile = get_object_or_404(CandidateProfile, pk=profile_id)
    company = None

    if request.user.is_candidate:
        if profile.user_id != request.user.id:
            raise PermissionDenied('You may only download your own resume.')
    elif request.user.is_recruiter_side:
        company = get_active_company(request.user)
        has_access = TalentPoolEntry.objects.filter(
            company=company, candidate_profile=profile
        ).exists()
        if not has_access:
            raise PermissionDenied('This candidate is not in your company talent pool.')
    else:
        raise PermissionDenied()

    if not profile.resume_file:
        raise Http404('No resume PDF stored for this candidate.')

    record_audit(
        action=AuditAction.RESUME_DOWNLOADED,
        target_type='CandidateProfile',
        target_id=profile.pk,
        actor=request.user,
        company=company,
    )
    filename = Path(profile.resume_file.name).name
    return FileResponse(profile.resume_file.open('rb'), as_attachment=True, filename=filename)
