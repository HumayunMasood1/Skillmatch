from apps.candidates.models import CandidateProfile, PoolEntrySkill, SkillSource, TalentPoolEntry


def sync_pool_entry_skills(
    pool_entry: TalentPoolEntry,
    profile: CandidateProfile,
    previous_skill_slugs: set[str] | None = None,
) -> None:
    """Sync non-recruiter-verified PoolEntrySkill rows with CandidateProfile skills.

    Recruiter-verified skills (SkillSource.RECRUITER_VERIFIED) on the TalentPoolEntry
    are always preserved. When a recruiter has explicitly curated skills for the company
    (skills_verified=True), only newly added candidate profile skills are propagated so
    skills previously excluded by that company's recruiter are not re-introduced.
    """
    current_profile_skills = list(profile.profile_skills.select_related('skill'))
    current_slugs = {ps.skill.slug for ps in current_profile_skills}

    pool_entry.pool_skills.exclude(source=SkillSource.RECRUITER_VERIFIED).exclude(
        skill__slug__in=current_slugs
    ).delete()

    if pool_entry.skills_verified:
        if previous_skill_slugs is not None:
            added_slugs = current_slugs - previous_skill_slugs
            skills_to_add = [ps for ps in current_profile_skills if ps.skill.slug in added_slugs]
        else:
            skills_to_add = []
    else:
        skills_to_add = current_profile_skills

    for ps in skills_to_add:
        PoolEntrySkill.objects.get_or_create(
            pool_entry=pool_entry,
            skill=ps.skill,
            defaults={'source': ps.source or SkillSource.SELF_REPORTED},
        )


def sync_pool_entries_for_profile(
    profile: CandidateProfile,
    previous_skill_slugs: set[str] | None = None,
) -> None:
    """Propagate CandidateProfile skill changes across all associated TalentPoolEntry records."""
    for pool_entry in profile.talent_pool_entries.all():
        sync_pool_entry_skills(pool_entry, profile, previous_skill_slugs=previous_skill_slugs)
