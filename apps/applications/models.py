from django.db import models
from apps.candidates.models import CandidateProfile, TalentPoolEntry
from apps.companies.models import Company
from apps.vacancies.models import JobVacancy


class ApplicationStatus(models.TextChoices):
    NEW = 'NEW', 'New'
    UNDER_REVIEW = 'UNDER_REVIEW', 'Under Review'
    SHORTLISTED = 'SHORTLISTED', 'Shortlisted'
    REJECTED = 'REJECTED', 'Rejected'
    HIRED = 'HIRED', 'Hired'
    WITHDRAWN = 'WITHDRAWN', 'Withdrawn'


RECRUITER_ALLOWED_STATUSES = {
    ApplicationStatus.NEW,
    ApplicationStatus.UNDER_REVIEW,
    ApplicationStatus.SHORTLISTED,
    ApplicationStatus.REJECTED,
    ApplicationStatus.HIRED,
}


class Application(models.Model):
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='applications',
    )
    vacancy = models.ForeignKey(
        JobVacancy,
        on_delete=models.CASCADE,
        related_name='applications',
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name='applications',
    )
    talent_pool_entry = models.ForeignKey(
        TalentPoolEntry,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='applications',
    )
    status = models.CharField(
        max_length=20,
        choices=ApplicationStatus.choices,
        default=ApplicationStatus.NEW,
        db_index=True,
    )
    compatibility_score = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    score_breakdown_json = models.JSONField(default=dict, blank=True)
    matched_skills_json = models.JSONField(default=list, blank=True)
    missing_skills_json = models.JSONField(default=list, blank=True)
    needs_manual_review = models.BooleanField(default=False, db_index=True)

    applied_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'sm_applications'
        ordering = ['-compatibility_score', '-applied_at']
        constraints = [
            models.UniqueConstraint(
                fields=['vacancy', 'candidate_profile'],
                name='uniq_vacancy_candidate_application',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['vacancy', '-compatibility_score']),
        ]

    def __str__(self):
        return f'{self.candidate_profile} -> {self.vacancy.title} ({self.status})'
