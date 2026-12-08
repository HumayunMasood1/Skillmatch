from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from apps.companies.models import Company


class EducationLevel(models.IntegerChoices):
    NOT_REQUIRED = 0, 'Not Required'
    HIGH_SCHOOL = 1, 'High School / Diploma'
    ASSOCIATE = 2, 'Associate Degree'
    BACHELORS = 3, "Bachelor's Degree"
    MASTERS = 4, "Master's Degree"
    DOCTORATE = 5, 'Doctorate / PhD'


class VacancyStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PUBLISHED = 'PUBLISHED', 'Published'
    CLOSED = 'CLOSED', 'Closed'


class EmploymentType(models.TextChoices):
    FULL_TIME = 'FULL_TIME', 'Full-Time'
    PART_TIME = 'PART_TIME', 'Part-Time'
    CONTRACT = 'CONTRACT', 'Contract'
    INTERNSHIP = 'INTERNSHIP', 'Internship'


class Skill(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=110, unique=True, db_index=True)
    category = models.CharField(max_length=80, blank=True, default='Technical')
    aliases = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = 'sm_skills'
        ordering = ['name']

    def __str__(self):
        return self.name

    @classmethod
    def normalize_name(cls, raw_name: str) -> str:
        return ' '.join(raw_name.strip().split())


class JobVacancy(models.Model):
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='vacancies',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_vacancies',
    )
    title = models.CharField(max_length=180)
    department = models.CharField(max_length=120, blank=True, default='')
    location = models.CharField(max_length=140, blank=True, default='Remote / Hybrid')
    employment_type = models.CharField(
        max_length=20,
        choices=EmploymentType.choices,
        default=EmploymentType.FULL_TIME,
    )
    min_experience_years = models.PositiveIntegerField(default=0)
    required_education_level = models.IntegerField(
        choices=EducationLevel.choices,
        default=EducationLevel.BACHELORS,
    )
    required_education_field = models.CharField(max_length=140, blank=True, default='')
    description = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=VacancyStatus.choices,
        default=VacancyStatus.DRAFT,
        db_index=True,
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'sm_job_vacancies'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['status', 'published_at']),
        ]

    def __str__(self):
        return f'{self.title} — {self.company.name}'

    @property
    def required_skills_list(self):
        return [vs.skill.name for vs in self.vacancy_skills.select_related('skill').filter(is_required=True)]

    @property
    def preferred_skills_list(self):
        return [vs.skill.name for vs in self.vacancy_skills.select_related('skill').filter(is_required=False)]

    def validate_publishable(self):
        if not self.vacancy_skills.filter(is_required=True).exists():
            raise ValidationError(
                'Vacancy must contain at least one required skill before publishing.'
            )


class VacancySkill(models.Model):
    vacancy = models.ForeignKey(
        JobVacancy,
        on_delete=models.CASCADE,
        related_name='vacancy_skills',
    )
    skill = models.ForeignKey(
        Skill,
        on_delete=models.CASCADE,
        related_name='vacancy_links',
    )
    is_required = models.BooleanField(default=True, db_index=True)

    class Meta:
        db_table = 'sm_vacancy_skills'
        constraints = [
            models.UniqueConstraint(fields=['vacancy', 'skill'], name='uniq_vacancy_skill'),
        ]

    def __str__(self):
        kind = 'Required' if self.is_required else 'Preferred'
        return f'{self.vacancy.title}: {self.skill.name} ({kind})'
