from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.db import models
from django.utils import timezone


class UserRole(models.TextChoices):
    HR_ADMIN = 'HR_ADMIN', 'HR Administrator'
    RECRUITER = 'RECRUITER', 'Recruiter'
    CANDIDATE = 'CANDIDATE', 'Candidate / Job Seeker'


class ThemeChoice(models.TextChoices):
    SIGNATURE = 'signature', 'SkillMatch Signature'
    WARM_BEIGE = 'warm_beige', 'Warm Beige'
    MIDNIGHT_DARK = 'midnight_dark', 'Midnight Dark'
    GRAPHITE_MINIMAL = 'graphite_minimal', 'Graphite Minimal'


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError('Email address is required.')
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', UserRole.HR_ADMIN)
        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')
        return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField(unique=True, max_length=255, db_index=True)
    full_name = models.CharField(max_length=160)
    role = models.CharField(
        max_length=20,
        choices=UserRole.choices,
        default=UserRole.CANDIDATE,
        db_index=True,
    )
    theme_preference = models.CharField(
        max_length=32,
        choices=ThemeChoice.choices,
        default=ThemeChoice.SIGNATURE,
    )
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    is_email_verified = models.BooleanField(default=False)

    last_activity_at = models.DateTimeField(default=timezone.now, db_index=True)
    deletion_requested_at = models.DateTimeField(null=True, blank=True)
    deletion_scheduled_for = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['full_name']

    class Meta:
        db_table = 'sm_users'
        indexes = [
            models.Index(fields=['role', 'is_active']),
            models.Index(fields=['last_activity_at']),
        ]

    def __str__(self):
        return f'{self.full_name} ({self.email})'

    @property
    def is_recruiter_side(self):
        return self.role in (UserRole.HR_ADMIN, UserRole.RECRUITER)

    @property
    def is_candidate(self):
        return self.role == UserRole.CANDIDATE
