from django.conf import settings
from django.db import models
from django.utils import timezone
from apps.companies.models import Company
from apps.vacancies.models import EducationLevel, Skill


class CandidateProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='candidate_profile',
    )
    full_name = models.CharField(max_length=180, blank=True, default='')
    email = models.EmailField(max_length=255, null=True, blank=True, unique=True, db_index=True)
    phone = models.CharField(max_length=40, blank=True, default='')
    headline = models.CharField(max_length=200, blank=True, default='')
    years_experience = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    education_level = models.IntegerField(
        choices=EducationLevel.choices,
        null=True,
        blank=True,
    )
    education_summary = models.TextField(blank=True, default='')
    experience_summary = models.TextField(blank=True, default='')
    projects_summary = models.TextField(blank=True, default='')
    resume_file = models.FileField(upload_to='resumes/profiles/%Y/%m/', null=True, blank=True)
    resume_sha256 = models.CharField(max_length=64, blank=True, default='', db_index=True)
    parsed_data_json = models.JSONField(default=dict, blank=True)

    needs_manual_review = models.BooleanField(default=False, db_index=True)
    review_flags = models.JSONField(default=list, blank=True)

    # Privacy & Consent
    consent_given = models.BooleanField(default=False)
    consent_updated_at = models.DateTimeField(null=True, blank=True)
    last_activity_at = models.DateTimeField(default=timezone.now, db_index=True)
    is_anonymized = models.BooleanField(default=False)

    # Verification token for securely linking an HR-uploaded profile to a registered Candidate user
    link_verification_code = models.CharField(max_length=12, blank=True, default='')
    link_verification_expires_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'sm_candidate_profiles'
        indexes = [
            models.Index(fields=['last_activity_at', 'is_anonymized']),
        ]

    def __str__(self):
        return self.full_name or self.email or f'Candidate #{self.pk}'

    @property
    def skill_names(self):
        return list(
            self.profile_skills.select_related('skill').values_list('skill__name', flat=True)
        )

    @property
    def completion_percentage(self):
        checks = [
            bool(self.full_name.strip()),
            bool(self.email),
            bool(self.phone.strip()),
            self.years_experience is not None,
            self.education_level is not None,
            bool(self.resume_file),
            self.profile_skills.exists(),
            self.consent_given,
        ]
        return int(round((sum(checks) / len(checks)) * 100))


class SkillSource(models.TextChoices):
    PARSED = 'PARSED', 'Resume Parsed'
    SELF_REPORTED = 'SELF_REPORTED', 'Candidate Self-Reported'
    RECRUITER_VERIFIED = 'RECRUITER_VERIFIED', 'Recruiter Verified'


class ProfileSkill(models.Model):
    profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name='profile_skills',
    )
    skill = models.ForeignKey(
        Skill,
        on_delete=models.CASCADE,
        related_name='candidate_profile_links',
    )
    source = models.CharField(
        max_length=24,
        choices=SkillSource.choices,
        default=SkillSource.PARSED,
    )
    verified = models.BooleanField(default=False)

    class Meta:
        db_table = 'sm_profile_skills'
        constraints = [
            models.UniqueConstraint(fields=['profile', 'skill'], name='uniq_profile_skill'),
        ]

    def __str__(self):
        return f'{self.profile} - {self.skill.name}'


class TalentPoolSource(models.TextChoices):
    BULK_UPLOAD = 'BULK_UPLOAD', 'Bulk Resume Upload'
    DIRECT_APPLICATION = 'DIRECT_APPLICATION', 'Direct Application'
    MANUAL = 'MANUAL', 'Manual Entry'


class TalentPoolEntry(models.Model):
    """Company-isolated talent pool record. Private notes and ratings are strictly hidden from candidates."""
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='talent_pool_entries',
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name='talent_pool_entries',
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='added_pool_entries',
    )
    source = models.CharField(
        max_length=24,
        choices=TalentPoolSource.choices,
        default=TalentPoolSource.BULK_UPLOAD,
    )
    internal_notes = models.TextField(blank=True, default='')
    recruiter_rating = models.PositiveSmallIntegerField(null=True, blank=True)
    needs_manual_review = models.BooleanField(default=False)
    review_verified = models.BooleanField(default=False)
    verified_years_experience = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    verified_education_level = models.IntegerField(
        choices=EducationLevel.choices,
        null=True,
        blank=True,
    )
    skills_verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'sm_talent_pool_entries'
        constraints = [
            models.UniqueConstraint(fields=['company', 'candidate_profile'], name='uniq_company_candidate_pool'),
        ]
        indexes = [
            models.Index(fields=['company', 'needs_manual_review']),
        ]

    def __str__(self):
        return f'{self.company.name}: {self.candidate_profile}'

    @property
    def effective_years_experience(self):
        if self.verified_years_experience is not None:
            return self.verified_years_experience
        return self.candidate_profile.years_experience

    @property
    def effective_education_level(self):
        if self.verified_education_level is not None:
            return self.verified_education_level
        return self.candidate_profile.education_level

    @property
    def effective_education_display(self):
        if self.verified_education_level is not None:
            return self.get_verified_education_level_display()
        return self.candidate_profile.get_education_level_display()

    @property
    def effective_needs_manual_review(self):
        if self.review_verified:
            return self.needs_manual_review
        return self.needs_manual_review or self.candidate_profile.needs_manual_review


class PoolEntrySkill(models.Model):
    pool_entry = models.ForeignKey(
        TalentPoolEntry,
        on_delete=models.CASCADE,
        related_name='pool_skills',
    )
    skill = models.ForeignKey(
        Skill,
        on_delete=models.CASCADE,
        related_name='pool_entry_links',
    )
    source = models.CharField(
        max_length=24,
        choices=SkillSource.choices,
        default=SkillSource.PARSED,
    )

    class Meta:
        db_table = 'sm_pool_entry_skills'
        constraints = [
            models.UniqueConstraint(fields=['pool_entry', 'skill'], name='uniq_pool_entry_skill'),
        ]

    def __str__(self):
        return f'{self.pool_entry} - {self.skill.name}'
