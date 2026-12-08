from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify


class Company(models.Model):
    name = models.CharField(max_length=180, unique=True)
    slug = models.SlugField(max_length=200, unique=True, db_index=True)
    industry = models.CharField(max_length=120, blank=True, default='')
    website = models.URLField(blank=True, default='')
    description = models.TextField(blank=True, default='')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'sm_companies'
        verbose_name_plural = 'Companies'
        indexes = [models.Index(fields=['slug', 'is_active'])]

    @classmethod
    def normalize_name(cls, raw_name: str) -> str:
        return ' '.join((raw_name or '').strip().split())

    def clean(self):
        super().clean()
        self.name = self.normalize_name(self.name)
        if not self.name:
            raise ValidationError({'name': 'Company name cannot be empty or whitespace only.'})
        if len(self.name) > 180:
            raise ValidationError({'name': 'Company name must be 180 characters or fewer.'})
        if Company.objects.filter(name__iexact=self.name).exclude(pk=self.pk).exists():
            raise ValidationError({'name': 'A company workspace with this name already exists.'})

    def save(self, *args, **kwargs):
        self.name = self.normalize_name(self.name)
        if not self.name:
            raise ValidationError({'name': 'Company name cannot be empty or whitespace only.'})
        if not self.slug:
            base = (slugify(self.name) or 'company')[:185]
            candidate = base
            counter = 1
            while Company.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
                counter += 1
                candidate = f'{base}-{counter}'
            self.slug = candidate
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class MembershipRole(models.TextChoices):
    HR_ADMIN = 'HR_ADMIN', 'HR Administrator'
    RECRUITER = 'RECRUITER', 'Recruiter'


class Membership(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='company_memberships',
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='memberships',
    )
    role = models.CharField(
        max_length=20,
        choices=MembershipRole.choices,
        default=MembershipRole.RECRUITER,
    )
    is_active = models.BooleanField(default=True, db_index=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'sm_memberships'
        constraints = [
            models.UniqueConstraint(fields=['user', 'company'], name='uniq_user_company_membership'),
        ]
        indexes = [
            models.Index(fields=['company', 'role', 'is_active']),
        ]

    def __str__(self):
        return f'{self.user.email} -> {self.company.name} ({self.role})'
