from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from apps.applications.models import Application, ApplicationStatus
from apps.audit.models import AuditAction
from apps.audit.services import record_audit
from apps.candidates.models import TalentPoolEntry
from apps.matching.services import score_candidate_for_vacancy
from apps.vacancies.models import JobVacancy, VacancyStatus


def assign_pool_entry_to_vacancy(
    pool_entry: TalentPoolEntry,
    vacancy: JobVacancy,
    *,
    actor=None,
) -> Application:
    """Assign a company TalentPoolEntry to a same-company JobVacancy and compute initial match score."""
    if pool_entry.company_id != vacancy.company_id:
        raise PermissionDenied('Talent pool entry and vacancy must belong to the same company.')

    if vacancy.status == VacancyStatus.CLOSED:
        raise ValidationError('Cannot assign candidates to a closed vacancy.')

    with transaction.atomic():
        if Application.objects.filter(
            vacancy=vacancy,
            candidate_profile=pool_entry.candidate_profile,
        ).exists():
            raise ValidationError(f'Candidate is already assigned to "{vacancy.title}".')

        match = score_candidate_for_vacancy(
            pool_entry.candidate_profile,
            vacancy,
            pool_entry=pool_entry,
        )
        try:
            application = Application.objects.create(
                company=vacancy.company,
                vacancy=vacancy,
                candidate_profile=pool_entry.candidate_profile,
                talent_pool_entry=pool_entry,
                status=ApplicationStatus.NEW,
                compatibility_score=match.overall_score,
                score_breakdown_json=match.to_dict(),
                matched_skills_json=match.matched_skills,
                missing_skills_json=match.missing_skills,
                needs_manual_review=match.needs_manual_review,
            )
        except IntegrityError as exc:
            raise ValidationError(f'Candidate is already assigned to "{vacancy.title}".') from exc

        record_audit(
            action=AuditAction.CANDIDATE_ASSIGNED,
            target_type='Application',
            target_id=application.pk,
            actor=actor,
            company=vacancy.company,
            metadata={
                'vacancy_id': vacancy.pk,
                'pool_entry_id': pool_entry.pk,
                'compatibility_score': float(match.overall_score),
            },
        )
        return application
