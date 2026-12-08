from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.accounts.models import User, UserRole
from apps.applications.models import Application, ApplicationStatus
from apps.candidates.models import (
    CandidateProfile,
    PoolEntrySkill,
    ProfileSkill,
    SkillSource,
    TalentPoolEntry,
    TalentPoolSource,
)
from apps.companies.models import Company, Membership, MembershipRole
from apps.matching.services import score_candidate_for_vacancy
from apps.vacancies.models import EducationLevel, EmploymentType, JobVacancy, Skill, VacancySkill, VacancyStatus


class Command(BaseCommand):
    help = 'Seed multi-tenant SkillMatch demonstration data for live presentation.'

    def handle(self, *args, **options):
        if Company.objects.filter(slug='northstar-labs').exists():
            self.stdout.write(self.style.NOTICE('Demo data already present. Skipping seed.'))
            return

        with transaction.atomic():
            skills_list = [
                'Python', 'Django', 'MySQL', 'PostgreSQL', 'Redis', 'Celery',
                'Docker', 'Tailwind CSS', 'Alpine.js', 'REST APIs', 'Git',
                'PyMuPDF', 'TypeScript', 'React', 'AWS', 'Linux', 'Unit Testing',
            ]
            skill_map = {}
            for sname in skills_list:
                skill, _ = Skill.objects.get_or_create(
                    slug=slugify(sname),
                    defaults={'name': sname, 'category': 'Technical'},
                )
                skill_map[sname] = skill

            # Company 1: Northstar Labs
            northstar = Company.objects.create(
                name='Northstar Labs',
                slug='northstar-labs',
                industry='Enterprise Cloud & FinTech',
                website='https://northstar.example.com',
                description='Building resilient financial infrastructure and distributed backend services.',
            )
            hr_admin_1 = User.objects.create_user(
                email='hr.admin@northstar.demo',
                password='SkillMatch2026!',
                full_name='Amira Hassan',
                role=UserRole.HR_ADMIN,
                is_email_verified=True,
            )
            Membership.objects.create(user=hr_admin_1, company=northstar, role=MembershipRole.HR_ADMIN)

            recruiter_1 = User.objects.create_user(
                email='recruiter@northstar.demo',
                password='SkillMatch2026!',
                full_name='Daniel Cho',
                role=UserRole.RECRUITER,
                is_email_verified=True,
            )
            Membership.objects.create(user=recruiter_1, company=northstar, role=MembershipRole.RECRUITER)

            # Company 2: Meridian Cloud (for multi-tenant isolation demonstration)
            meridian = Company.objects.create(
                name='Meridian Cloud',
                slug='meridian-cloud',
                industry='Healthcare Data Systems',
                website='https://meridian.example.com',
                description='HIPAA-ready clinical workflow software.',
            )
            hr_admin_2 = User.objects.create_user(
                email='hr.admin@meridian.demo',
                password='SkillMatch2026!',
                full_name='Clara Lindqvist',
                role=UserRole.HR_ADMIN,
                is_email_verified=True,
            )
            Membership.objects.create(user=hr_admin_2, company=meridian, role=MembershipRole.HR_ADMIN)

            # Vacancies for Northstar Labs
            v1 = JobVacancy.objects.create(
                company=northstar,
                created_by=hr_admin_1,
                title='Senior Python & Django Backend Engineer',
                department='Platform Engineering',
                location='Hybrid · London / Remote',
                employment_type=EmploymentType.FULL_TIME,
                min_experience_years=4,
                required_education_level=EducationLevel.BACHELORS,
                required_education_field='Computer Science or Software Engineering',
                description=(
                    'Design multi-tenant Django services backed by MySQL 8.4, Redis queues, '
                    'and containerized Celery workers.'
                ),
                status=VacancyStatus.PUBLISHED,
                published_at=timezone.now(),
            )
            for s in ['Python', 'Django', 'MySQL', 'Celery', 'Redis', 'Docker']:
                VacancySkill.objects.create(vacancy=v1, skill=skill_map[s], is_required=True)
            for s in ['REST APIs', 'Unit Testing', 'Linux']:
                VacancySkill.objects.create(vacancy=v1, skill=skill_map[s], is_required=False)

            v2 = JobVacancy.objects.create(
                company=northstar,
                created_by=recruiter_1,
                title='Full-Stack Web Engineer (Tailwind & Alpine)',
                department='Product Engineering',
                location='Remote',
                employment_type=EmploymentType.FULL_TIME,
                min_experience_years=2,
                required_education_level=EducationLevel.BACHELORS,
                description='Build accessible SaaS interfaces using Django Templates, Tailwind CSS v4, and Alpine.js.',
                status=VacancyStatus.PUBLISHED,
                published_at=timezone.now(),
            )
            for s in ['Python', 'Django', 'Tailwind CSS', 'Alpine.js']:
                VacancySkill.objects.create(vacancy=v2, skill=skill_map[s], is_required=True)
            for s in ['MySQL', 'Docker', 'Git']:
                VacancySkill.objects.create(vacancy=v2, skill=skill_map[s], is_required=False)

            # Vacancy for Meridian Cloud
            v3 = JobVacancy.objects.create(
                company=meridian,
                created_by=hr_admin_2,
                title='Data Platform Engineer',
                department='Data Systems',
                location='On-site · Toronto',
                employment_type=EmploymentType.FULL_TIME,
                min_experience_years=3,
                required_education_level=EducationLevel.MASTERS,
                description='Build secure ETL pipelines and relational data models.',
                status=VacancyStatus.PUBLISHED,
                published_at=timezone.now(),
            )
            for s in ['Python', 'PostgreSQL', 'Docker', 'AWS']:
                VacancySkill.objects.create(vacancy=v3, skill=skill_map[s], is_required=True)

            # Registered Candidate Account
            cand_user = User.objects.create_user(
                email='candidate@skillmatch.demo',
                password='SkillMatch2026!',
                full_name='Tariq Mahmood',
                role=UserRole.CANDIDATE,
                is_email_verified=True,
            )
            cand_profile = CandidateProfile.objects.create(
                user=cand_user,
                full_name='Tariq Mahmood',
                email='candidate@skillmatch.demo',
                phone='+44 7700 900412',
                headline='Backend Python & Django Developer',
                years_experience=4.5,
                education_level=EducationLevel.BACHELORS,
                education_summary='B.Sc. Computer Science (Honors)',
                experience_summary='4.5 years building multi-tenant SaaS APIs with Django, MySQL, Celery, and Docker.',
                consent_given=True,
                consent_updated_at=timezone.now(),
            )
            for s in ['Python', 'Django', 'MySQL', 'Celery', 'Docker', 'REST APIs', 'Git']:
                ProfileSkill.objects.create(profile=cand_profile, skill=skill_map[s], source=SkillSource.SELF_REPORTED)

            # Unlinked HR-uploaded Candidate Profile (for demonstrating profile linking verification)
            unlinked_profile = CandidateProfile.objects.create(
                user=None,
                full_name='Elena Rostova',
                email='elena.rostova@candidate.demo',
                phone='+1 555 248 9910',
                headline='Systems & DevOps Engineer',
                years_experience=6.0,
                education_level=EducationLevel.MASTERS,
                education_summary='M.Sc. Distributed Computing',
                experience_summary='6 years operating containerized Python & Redis workloads.',
                consent_given=True,
                consent_updated_at=timezone.now(),
            )
            for s in ['Python', 'Django', 'MySQL', 'Redis', 'Celery', 'Docker', 'Linux', 'Unit Testing']:
                ProfileSkill.objects.create(profile=unlinked_profile, skill=skill_map[s], source=SkillSource.PARSED)

            # Create TalentPoolEntries & Applications for Northstar Labs
            for idx, (prof, status) in enumerate([
                (cand_profile, ApplicationStatus.UNDER_REVIEW),
                (unlinked_profile, ApplicationStatus.SHORTLISTED),
            ]):
                pool = TalentPoolEntry.objects.create(
                    company=northstar,
                    candidate_profile=prof,
                    added_by=recruiter_1,
                    source=TalentPoolSource.DIRECT_APPLICATION if prof.user else TalentPoolSource.BULK_UPLOAD,
                    internal_notes='Strong backend systems background.' if idx == 1 else '',
                )
                for ps in prof.profile_skills.select_related('skill'):
                    PoolEntrySkill.objects.create(pool_entry=pool, skill=ps.skill, source=ps.source)

                match = score_candidate_for_vacancy(prof, v1, pool_entry=pool)
                Application.objects.create(
                    company=northstar,
                    vacancy=v1,
                    candidate_profile=prof,
                    talent_pool_entry=pool,
                    status=status,
                    compatibility_score=match.overall_score,
                    score_breakdown_json=match.to_dict(),
                    matched_skills_json=match.matched_skills,
                    missing_skills_json=match.missing_skills,
                    needs_manual_review=match.needs_manual_review,
                )

        self.stdout.write(self.style.SUCCESS('SkillMatch demo data seeded successfully.'))
