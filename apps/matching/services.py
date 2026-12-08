from apps.candidates.models import CandidateProfile, SkillSource, TalentPoolEntry
from apps.vacancies.models import JobVacancy
from .engine import MatchResult, calculate_match


def _merge_unique_skills(*skill_lists: list[str]) -> list[str]:
    merged: dict[str, str] = {}
    for skills in skill_lists:
        for name in skills:
            key = ' '.join(name.strip().split()).lower()
            if key and key not in merged:
                merged[key] = name
    return list(merged.values())


def score_candidate_for_vacancy(
    profile: CandidateProfile,
    vacancy: JobVacancy,
    pool_entry: TalentPoolEntry | None = None,
) -> MatchResult:
    """Evaluates a CandidateProfile (or company TalentPoolEntry) against a JobVacancy."""
    req_skills = list(
        vacancy.vacancy_skills.select_related('skill')
        .filter(is_required=True)
        .values_list('skill__name', flat=True)
    )
    pref_skills = list(
        vacancy.vacancy_skills.select_related('skill')
        .filter(is_required=False)
        .values_list('skill__name', flat=True)
    )

    if pool_entry is not None:
        if pool_entry.skills_verified:
            cand_skills = list(
                pool_entry.pool_skills.select_related('skill').values_list('skill__name', flat=True)
            )
        else:
            profile_skills = list(
                profile.profile_skills.select_related('skill').values_list('skill__name', flat=True)
            )
            verified_skills = list(
                pool_entry.pool_skills.filter(source=SkillSource.RECRUITER_VERIFIED)
                .select_related('skill')
                .values_list('skill__name', flat=True)
            )
            cand_skills = _merge_unique_skills(profile_skills, verified_skills)

        years_exp = (
            pool_entry.verified_years_experience
            if pool_entry.verified_years_experience is not None
            else profile.years_experience
        )
        edu_level = (
            pool_entry.verified_education_level
            if pool_entry.verified_education_level is not None
            else profile.education_level
        )
        has_review_flags = (
            pool_entry.needs_manual_review
            if pool_entry.review_verified
            else (profile.needs_manual_review or pool_entry.needs_manual_review)
        )
    else:
        cand_skills = list(
            profile.profile_skills.select_related('skill').values_list('skill__name', flat=True)
        )
        years_exp = profile.years_experience
        edu_level = profile.education_level
        has_review_flags = profile.needs_manual_review

    return calculate_match(
        required_skills=req_skills,
        preferred_skills=pref_skills,
        min_experience_years=vacancy.min_experience_years,
        required_education_level=vacancy.required_education_level,
        candidate_skills=cand_skills,
        candidate_years_experience=float(years_exp) if years_exp is not None else None,
        candidate_education_level=edu_level,
        candidate_has_review_flags=has_review_flags,
    )


def apply_match_to_application(application, match: MatchResult) -> None:
    """Populate compatibility score, breakdown, explanation, and review fields without altering status."""
    application.compatibility_score = match.overall_score
    application.score_breakdown_json = match.to_dict()
    application.matched_skills_json = match.matched_skills
    application.missing_skills_json = match.missing_skills
    application.needs_manual_review = match.needs_manual_review


def recalculate_applications_for_vacancy(vacancy: JobVacancy) -> int:
    """Recalculate scores for all applications belonging to a vacancy and its company while preserving statuses."""
    from apps.applications.models import Application

    updated_count = 0
    apps = (
        Application.objects.filter(vacancy=vacancy, company=vacancy.company)
        .select_related('candidate_profile', 'talent_pool_entry')
    )
    for app in apps:
        match = score_candidate_for_vacancy(
            app.candidate_profile,
            vacancy,
            pool_entry=app.talent_pool_entry,
        )
        apply_match_to_application(app, match)
        app.save(update_fields=[
            'compatibility_score',
            'score_breakdown_json',
            'matched_skills_json',
            'missing_skills_json',
            'needs_manual_review',
        ])
        updated_count += 1
    return updated_count
