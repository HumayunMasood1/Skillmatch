from datetime import timedelta
from unittest.mock import patch

from celery.exceptions import Retry, SoftTimeLimitExceeded
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from config.celery import app as celery_app
from apps.accounts.models import User, UserRole
from apps.applications.models import Application, ApplicationStatus
from apps.audit.models import AuditAction, AuditLog
from apps.audit.tasks import run_retention_purge
from apps.candidates.models import CandidateProfile, PoolEntrySkill, ProfileSkill, SkillSource, TalentPoolEntry
from apps.companies.models import Company, Membership, MembershipRole
from apps.resumes.models import BatchStatus, FileProcessingStatus, ResumeProcessingLog, UploadBatch
from apps.resumes.parser import ParsedResumeData
from apps.resumes.tasks import (
    TransientResumeError,
    finalize_batch_counters,
    process_single_resume_log,
    process_single_resume_task,
    recover_stale_processing_logs,
)
from apps.vacancies.models import EducationLevel, EmploymentType, JobVacancy, Skill, VacancySkill, VacancyStatus


class MultiTenantAndWorkflowTests(TestCase):
    def setUp(self):
        self.comp_a = Company.objects.create(name='Alpha Corp')
        self.comp_b = Company.objects.create(name='Beta Corp')

        self.hr_a = User.objects.create_user(
            email='hra@alpha.test', password='Password123!', full_name='HR Alpha', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_a, company=self.comp_a, role=MembershipRole.HR_ADMIN)

        self.hr_b = User.objects.create_user(
            email='hrb@beta.test', password='Password123!', full_name='HR Beta', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_b, company=self.comp_b, role=MembershipRole.HR_ADMIN)

        self.cand_user = User.objects.create_user(
            email='cand@example.test', password='Password123!', full_name='Candidate One', role=UserRole.CANDIDATE
        )
        self.cand_profile = CandidateProfile.objects.create(
            user=self.cand_user, full_name='Candidate One', email='cand@example.test',
            years_experience=3, education_level=EducationLevel.BACHELORS, consent_given=True,
        )

        self.skill_py = Skill.objects.create(name='Python', slug='python')
        self.vac_a = JobVacancy.objects.create(
            company=self.comp_a, created_by=self.hr_a, title='Alpha Backend',
            description='Backend engineering', status=VacancyStatus.DRAFT,
        )

    def test_vacancy_requires_at_least_one_required_skill_before_publish(self):
        with self.assertRaises(ValidationError):
            self.vac_a.validate_publishable()

        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)
        self.vac_a.validate_publishable()

    def test_cross_company_isolation_enforced(self):
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)
        self.vac_a.status = VacancyStatus.PUBLISHED
        self.vac_a.save()

        pool_a = TalentPoolEntry.objects.create(
            company=self.comp_a, candidate_profile=self.cand_profile, internal_notes='Private Alpha Note'
        )
        app_a = Application.objects.create(
            company=self.comp_a, vacancy=self.vac_a, candidate_profile=self.cand_profile,
            talent_pool_entry=pool_a, status=ApplicationStatus.NEW, compatibility_score=85,
        )

        # Log in as Beta HR Admin and verify Alpha resources are inaccessible
        self.client.force_login(self.hr_b)
        res_pool = self.client.get(reverse('candidates:recruiter_detail', args=[pool_a.pk]))
        self.assertEqual(res_pool.status_code, 404)

        res_rank = self.client.get(reverse('vacancies:rankings', args=[self.vac_a.pk]))
        self.assertEqual(res_rank.status_code, 404)

        res_status = self.client.post(
            reverse('applications:update_status', args=[app_a.pk]),
            {'status': ApplicationStatus.SHORTLISTED},
        )
        self.assertEqual(res_status.status_code, 404)

    def test_withdrawn_status_restricted_to_candidates_only(self):
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)
        self.vac_a.status = VacancyStatus.PUBLISHED
        self.vac_a.save()

        app = Application.objects.create(
            company=self.comp_a, vacancy=self.vac_a, candidate_profile=self.cand_profile,
            status=ApplicationStatus.NEW, compatibility_score=70,
        )

        # Recruiter cannot set WITHDRAWN
        self.client.force_login(self.hr_a)
        res = self.client.post(
            reverse('applications:update_status', args=[app.pk]),
            {'status': ApplicationStatus.WITHDRAWN},
        )
        self.assertEqual(res.status_code, 403)

        # Candidate can withdraw own application
        self.client.force_login(self.cand_user)
        res_cand = self.client.post(reverse('applications:withdraw', args=[app.pk]))
        self.assertEqual(res_cand.status_code, 302)
        app.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.WITHDRAWN)

    def test_12_month_retention_anonymizes_inactive_profiles(self):
        stale = CandidateProfile.objects.create(
            full_name='Old Applicant',
            email='old@example.test',
            phone='1234567890',
            last_activity_at=timezone.now() - timedelta(days=400),
        )
        result = run_retention_purge(months=12)
        self.assertGreaterEqual(result['anonymized_profiles'], 1)
        stale.refresh_from_db()
        self.assertTrue(stale.is_anonymized)
        self.assertIsNone(stale.email)
        self.assertEqual(stale.phone, '')
        self.assertTrue(AuditLog.objects.filter(action=AuditAction.RETENTION_PURGE).exists())

    def test_talent_pool_isolation_and_search(self):
        pool_a = TalentPoolEntry.objects.create(
            company=self.comp_a,
            candidate_profile=self.cand_profile,
            needs_manual_review=True,
        )
        self.client.force_login(self.hr_b)
        res_b = self.client.get(reverse('candidates:talent_pool'))
        self.assertEqual(res_b.status_code, 200)
        self.assertNotIn(pool_a, res_b.context['entries'])

        self.client.force_login(self.hr_a)
        res_a = self.client.get(reverse('candidates:talent_pool'), {'q': 'Candidate One', 'review': '1'})
        self.assertEqual(res_a.status_code, 200)
        self.assertIn(pool_a, res_a.context['entries'])

    def test_manual_review_verification_recalculates_company_scores(self):
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)
        self.vac_a.min_experience_years = 2
        self.vac_a.required_education_level = EducationLevel.BACHELORS
        self.vac_a.status = VacancyStatus.PUBLISHED
        self.vac_a.save()

        incomplete_profile = CandidateProfile.objects.create(
            full_name='Needs Review Applicant',
            email='review@example.test',
            needs_manual_review=True,
        )
        pool_entry = TalentPoolEntry.objects.create(
            company=self.comp_a,
            candidate_profile=incomplete_profile,
            needs_manual_review=True,
        )
        app = Application.objects.create(
            company=self.comp_a,
            vacancy=self.vac_a,
            candidate_profile=incomplete_profile,
            talent_pool_entry=pool_entry,
            compatibility_score=0,
            needs_manual_review=True,
        )

        self.client.force_login(self.hr_a)
        res = self.client.post(
            reverse('candidates:recruiter_detail', args=[pool_entry.pk]),
            {
                'internal_notes': 'Verified degrees and Python experience manually.',
                'recruiter_rating': '5',
                'verified_years_experience': '4',
                'verified_education_level': str(EducationLevel.BACHELORS),
                'verified_skills_csv': 'Python, Django',
                'mark_reviewed': 'on',
            },
        )
        self.assertEqual(res.status_code, 302)
        pool_entry.refresh_from_db()
        incomplete_profile.refresh_from_db()
        app.refresh_from_db()
        self.assertFalse(pool_entry.needs_manual_review)
        self.assertTrue(pool_entry.review_verified)
        self.assertEqual(float(pool_entry.verified_years_experience), 4.0)
        self.assertEqual(pool_entry.verified_education_level, EducationLevel.BACHELORS)
        self.assertTrue(incomplete_profile.needs_manual_review)
        self.assertIsNone(incomplete_profile.years_experience)
        self.assertIsNone(incomplete_profile.education_level)
        self.assertEqual(
            pool_entry.pool_skills.filter(source=SkillSource.RECRUITER_VERIFIED).count(),
            2,
        )
        self.assertEqual(float(app.compatibility_score), 100.0)
        self.assertFalse(app.needs_manual_review)

    def test_candidate_pdf_upload_preserves_extracted_skills_with_csv(self):
        ProfileSkill.objects.create(profile=self.cand_profile, skill=self.skill_py)
        fake_pdf = SimpleUploadedFile('cv.pdf', b'%PDF-1.7\nMock PDF content', content_type='application/pdf')
        parsed_mock = ParsedResumeData(
            full_name='Candidate One',
            email='cand@example.test',
            skills=['Django', 'MySQL'],
            needs_manual_review=False,
        )

        self.client.force_login(self.cand_user)
        with patch('apps.candidates.views.parse_resume_pdf_bytes', return_value=parsed_mock):
            res = self.client.post(
                reverse('candidates:profile_edit'),
                {
                    'full_name': 'Candidate One',
                    'skills_csv': 'Python',
                    'resume_file': fake_pdf,
                    'consent_given': 'on',
                },
            )
        self.assertEqual(res.status_code, 302)
        skill_names = set(self.cand_profile.profile_skills.values_list('skill__name', flat=True))
        self.assertEqual(skill_names, {'Python', 'Django', 'MySQL'})

    def test_incremental_batch_counters_and_status_api(self):
        batch = UploadBatch.objects.create(
            company=self.comp_a,
            uploaded_by=self.hr_a,
            attestation_accepted=True,
            total_files=2,
            status=BatchStatus.PROCESSING,
        )
        log1 = ResumeProcessingLog.objects.create(
            batch=batch, company=self.comp_a, original_filename='a.pdf',
            file_size_bytes=1200, status=FileProcessingStatus.COMPLETED,
        )
        log2 = ResumeProcessingLog.objects.create(
            batch=batch, company=self.comp_a, original_filename='b.pdf',
            file_size_bytes=1400, status=FileProcessingStatus.PENDING,
        )

        updated = finalize_batch_counters(str(batch.id))
        self.assertEqual(updated.processed_files, 1)
        self.assertEqual(updated.progress_percent, 50)
        self.assertEqual(updated.status, BatchStatus.PROCESSING)

        self.client.force_login(self.hr_a)
        api_res = self.client.get(reverse('resumes:batch_status_api', args=[batch.id]))
        self.assertEqual(api_res.status_code, 200)
        self.assertEqual(api_res.json()['progress_percent'], 50)

        log2.status = FileProcessingStatus.FAILED
        log2.save(update_fields=['status'])
        final_batch = finalize_batch_counters(str(batch.id))
        self.assertEqual(final_batch.progress_percent, 100)
        self.assertEqual(final_batch.status, BatchStatus.PARTIAL)

    def test_recruiter_workspace_registration_and_password_error_display(self):
        # Weak password must attach error to password field and render visibly
        bad_res = self.client.post(
            reverse('accounts:register_recruiter'),
            {
                'full_name': 'New Founder',
                'email': 'founder@gamma.test',
                'company_name': 'Gamma Labs',
                'industry': 'Software',
                'password': '123',
                'confirm_password': '123',
            },
        )
        self.assertEqual(bad_res.status_code, 200)
        self.assertTrue(bad_res.context['form'].errors.get('password'))
        self.assertContains(bad_res, 'too short')

        # Valid submission creates company + membership and redirects to dashboard
        ok_res = self.client.post(
            reverse('accounts:register_recruiter'),
            {
                'full_name': 'New Founder',
                'email': 'founder@gamma.test',
                'company_name': 'Gamma Labs',
                'industry': 'Software',
                'password': 'StrongPassword2026!',
                'confirm_password': 'StrongPassword2026!',
            },
        )
        self.assertRedirects(ok_res, reverse('core:dashboard'))
        self.assertTrue(Company.objects.filter(name='Gamma Labs').exists())


class ThemePersistenceAndCSRFTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='theme.user@example.test',
            password='StrongPassword2026!',
            full_name='Theme Tester',
            role=UserRole.CANDIDATE,
        )

    def _extract_meta_csrf(self, html: str) -> str:
        import re
        match = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html)
        self.assertIsNotNone(match, 'Expected csrf-token meta tag in rendered HTML.')
        return match.group(1)

    def test_csrf_cookie_remains_httponly(self):
        from django.conf import settings
        self.assertTrue(settings.CSRF_COOKIE_HTTPONLY)

    def test_missing_or_invalid_csrf_rejected_on_theme_endpoint(self):
        from django.test import Client
        csrf_client = Client(enforce_csrf_checks=True)
        get_res = csrf_client.get(reverse('core:landing'))
        self.assertEqual(get_res.status_code, 200)
        self.assertTrue(get_res.cookies['csrftoken']['httponly'])

        no_csrf = csrf_client.post(
            reverse('accounts:set_theme'),
            data='{"theme":"midnight_dark"}',
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(no_csrf.status_code, 403)

    def test_authenticated_user_persists_all_four_themes_with_csrf_meta(self):
        from django.test import Client
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)

        for theme_key in ('warm_beige', 'midnight_dark', 'graphite_minimal', 'signature'):
            page = csrf_client.get(reverse('core:settings'))
            self.assertEqual(page.status_code, 200)
            token = self._extract_meta_csrf(page.content.decode('utf-8'))

            res = csrf_client.post(
                reverse('accounts:set_theme'),
                data=f'{{"theme":"{theme_key}"}}',
                content_type='application/json',
                HTTP_X_CSRFTOKEN=token,
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()['theme'], theme_key)

            self.user.refresh_from_db()
            self.assertEqual(self.user.theme_preference, theme_key)

            # Verify theme persists across navigation and page refresh
            for nav_url in (reverse('core:dashboard'), reverse('vacancies:list'), reverse('core:settings')):
                nav_res = csrf_client.get(nav_url)
                self.assertEqual(nav_res.status_code, 200)
                self.assertContains(nav_res, f'data-theme="{theme_key}"')

    def test_anonymous_user_persists_theme_in_session_and_rejects_invalid(self):
        from django.test import Client
        csrf_client = Client(enforce_csrf_checks=True)

        landing = csrf_client.get(reverse('core:landing'))
        token = self._extract_meta_csrf(landing.content.decode('utf-8'))

        # Invalid theme returns 400 and does not alter session theme
        bad = csrf_client.post(
            reverse('accounts:set_theme'),
            data='{"theme":"nonexistent_theme"}',
            content_type='application/json',
            HTTP_X_CSRFTOKEN=token,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(bad.status_code, 400)

        # Valid theme updates session and persists across anonymous navigation
        ok = csrf_client.post(
            reverse('accounts:set_theme'),
            data='{"theme":"midnight_dark"}',
            content_type='application/json',
            HTTP_X_CSRFTOKEN=token,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(csrf_client.session['active_theme'], 'midnight_dark')

        for nav_url in (reverse('core:landing'), reverse('vacancies:list'), reverse('core:settings')):
            nav_res = csrf_client.get(nav_url)
            self.assertEqual(nav_res.status_code, 200)
            self.assertContains(nav_res, 'data-theme="midnight_dark"')

    def test_recruiter_persists_all_four_themes_and_base_loads_theme_manager(self):
        from django.test import Client
        company = Company.objects.create(name='Theme Corp')
        recruiter = User.objects.create_user(
            email='recruiter.theme@example.test',
            password='StrongPassword2026!',
            full_name='Recruiter Theme',
            role=UserRole.HR_ADMIN,
        )
        Membership.objects.create(user=recruiter, company=company, role=MembershipRole.HR_ADMIN)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(recruiter)

        for theme_key in ('warm_beige', 'midnight_dark', 'graphite_minimal', 'signature'):
            dash = csrf_client.get(reverse('core:dashboard'))
            self.assertEqual(dash.status_code, 200)
            html = dash.content.decode('utf-8')
            # theme.js must be loaded before Alpine.js so x-data="...themeManager(...)" never fails
            theme_js_pos = html.find('/static/js/theme.js')
            alpine_pos = html.find('alpinejs')
            self.assertGreater(theme_js_pos, -1)
            self.assertGreater(alpine_pos, theme_js_pos)

            token = self._extract_meta_csrf(html)
            res = csrf_client.post(
                reverse('accounts:set_theme'),
                data=f'{{"theme":"{theme_key}"}}',
                content_type='application/json',
                HTTP_X_CSRFTOKEN=token,
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()['theme'], theme_key)

            recruiter.refresh_from_db()
            self.assertEqual(recruiter.theme_preference, theme_key)

            for url_name in ('core:dashboard', 'core:settings'):
                page = csrf_client.get(reverse(url_name))
                self.assertEqual(page.status_code, 200)
                page_html = page.content.decode('utf-8')
                self.assertIn(f'data-theme="{theme_key}"', page_html)
                self.assertIn(f"themeManager('{theme_key}'", page_html)


class SkillSnapshotSyncAndIsolationTests(TestCase):
    def setUp(self):
        self.comp_a = Company.objects.create(name='Company Alpha')
        self.comp_b = Company.objects.create(name='Company Beta')

        self.hr_a = User.objects.create_user(
            email='hr.a@alpha.test', password='Password123!', full_name='HR A', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_a, company=self.comp_a, role=MembershipRole.HR_ADMIN)

        self.hr_b = User.objects.create_user(
            email='hr.b@beta.test', password='Password123!', full_name='HR B', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_b, company=self.comp_b, role=MembershipRole.HR_ADMIN)

        self.cand_user = User.objects.create_user(
            email='applicant@example.test', password='Password123!', full_name='Alex Applicant', role=UserRole.CANDIDATE
        )
        self.profile = CandidateProfile.objects.create(
            user=self.cand_user,
            full_name='Alex Applicant',
            email='applicant@example.test',
            years_experience=4,
            education_level=EducationLevel.BACHELORS,
            consent_given=True,
        )

        self.skill_py = Skill.objects.create(name='Python', slug='python')
        self.skill_dj = Skill.objects.create(name='Django', slug='django')
        self.skill_aws = Skill.objects.create(name='AWS', slug='aws')

        self.vac_a = JobVacancy.objects.create(
            company=self.comp_a,
            created_by=self.hr_a,
            title='Backend Engineer',
            description='Python and Django backend role',
            required_education_level=EducationLevel.NOT_REQUIRED,
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_dj, is_required=True)

        self.vac_b = JobVacancy.objects.create(
            company=self.comp_b,
            created_by=self.hr_b,
            title='Cloud Python Engineer',
            description='Python required, AWS preferred',
            required_education_level=EducationLevel.NOT_REQUIRED,
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_b, skill=self.skill_py, is_required=True)
        VacancySkill.objects.create(vacancy=self.vac_b, skill=self.skill_aws, is_required=False)

    def test_candidate_skill_additions_and_removals_recalculate_scores_preserving_status(self):
        ProfileSkill.objects.create(profile=self.profile, skill=self.skill_py, source=SkillSource.SELF_REPORTED)

        self.client.force_login(self.cand_user)
        self.assertEqual(self.client.post(reverse('applications:apply', args=[self.vac_a.pk])).status_code, 302)
        self.assertEqual(self.client.post(reverse('applications:apply', args=[self.vac_b.pk])).status_code, 302)

        app_a = Application.objects.get(vacancy=self.vac_a, candidate_profile=self.profile)
        app_b = Application.objects.get(vacancy=self.vac_b, candidate_profile=self.profile)
        app_a.status = ApplicationStatus.SHORTLISTED
        app_a.save(update_fields=['status'])
        app_b.status = ApplicationStatus.UNDER_REVIEW
        app_b.save(update_fields=['status'])

        self.assertEqual(float(app_a.compatibility_score), 50.0)
        self.assertEqual(app_a.matched_skills_json, ['Python'])
        self.assertEqual(app_a.missing_skills_json, ['Django'])

        # Candidate adds Django and AWS while keeping Python
        res_add = self.client.post(
            reverse('candidates:profile_edit'),
            {
                'full_name': 'Alex Applicant',
                'years_experience': '4',
                'education_level': str(EducationLevel.BACHELORS),
                'skills_csv': 'Python, Django, AWS',
                'consent_given': 'on',
            },
        )
        self.assertEqual(res_add.status_code, 302)
        app_a.refresh_from_db()
        app_b.refresh_from_db()
        self.assertEqual(float(app_a.compatibility_score), 100.0)
        self.assertEqual(app_a.matched_skills_json, ['Django', 'Python'])
        self.assertEqual(app_a.missing_skills_json, [])
        self.assertEqual(float(app_b.compatibility_score), 100.0)
        self.assertEqual(app_a.status, ApplicationStatus.SHORTLISTED)
        self.assertEqual(app_b.status, ApplicationStatus.UNDER_REVIEW)

        # Candidate removes Python and AWS, leaving only Django
        res_remove = self.client.post(
            reverse('candidates:profile_edit'),
            {
                'full_name': 'Alex Applicant',
                'years_experience': '4',
                'education_level': str(EducationLevel.BACHELORS),
                'skills_csv': 'Django',
                'consent_given': 'on',
            },
        )
        self.assertEqual(res_remove.status_code, 302)
        app_a.refresh_from_db()
        app_b.refresh_from_db()
        self.assertEqual(float(app_a.compatibility_score), 50.0)
        self.assertEqual(app_a.matched_skills_json, ['Django'])
        self.assertEqual(app_a.missing_skills_json, ['Python'])
        self.assertEqual(float(app_b.compatibility_score), 0.0)
        self.assertEqual(app_a.status, ApplicationStatus.SHORTLISTED)
        self.assertEqual(app_b.status, ApplicationStatus.UNDER_REVIEW)

    def test_recruiter_verified_skills_preserved_after_candidate_edits(self):
        ProfileSkill.objects.create(profile=self.profile, skill=self.skill_py, source=SkillSource.PARSED)

        self.client.force_login(self.cand_user)
        self.client.post(reverse('applications:apply', args=[self.vac_a.pk]))
        pool_a = TalentPoolEntry.objects.get(company=self.comp_a, candidate_profile=self.profile)
        app_a = Application.objects.get(vacancy=self.vac_a, candidate_profile=self.profile)
        app_a.status = ApplicationStatus.SHORTLISTED
        app_a.save(update_fields=['status'])

        # Recruiter in Company A verifies Python and Django on pool_a
        self.client.force_login(self.hr_a)
        res_verify = self.client.post(
            reverse('candidates:recruiter_detail', args=[pool_a.pk]),
            {
                'verified_years_experience': '4',
                'verified_education_level': str(EducationLevel.BACHELORS),
                'verified_skills_csv': 'Python, Django',
                'internal_notes': 'Verified in technical screen.',
            },
        )
        self.assertEqual(res_verify.status_code, 302)
        app_a.refresh_from_db()
        self.assertEqual(float(app_a.compatibility_score), 100.0)
        self.assertEqual(
            set(pool_a.pool_skills.filter(source=SkillSource.RECRUITER_VERIFIED).values_list('skill__slug', flat=True)),
            {'python', 'django'},
        )

        # Candidate later removes Python and Django from self-reported profile and adds AWS
        self.client.force_login(self.cand_user)
        self.client.post(
            reverse('candidates:profile_edit'),
            {
                'full_name': 'Alex Applicant',
                'years_experience': '4',
                'education_level': str(EducationLevel.BACHELORS),
                'skills_csv': 'AWS',
                'consent_given': 'on',
            },
        )
        app_a.refresh_from_db()
        self.assertEqual(float(app_a.compatibility_score), 100.0)
        self.assertEqual(app_a.status, ApplicationStatus.SHORTLISTED)
        self.assertEqual(
            set(pool_a.pool_skills.filter(source=SkillSource.RECRUITER_VERIFIED).values_list('skill__slug', flat=True)),
            {'python', 'django'},
        )
        self.assertTrue(
            PoolEntrySkill.objects.filter(
                pool_entry=pool_a, skill=self.skill_aws, source=SkillSource.SELF_REPORTED
            ).exists()
        )

    def test_recruiter_verification_in_company_a_never_modifies_company_b(self):
        shared_profile = CandidateProfile.objects.create(
            full_name='Shared Candidate',
            email='shared@example.test',
            needs_manual_review=True,
        )
        ProfileSkill.objects.create(profile=shared_profile, skill=self.skill_py, source=SkillSource.PARSED)

        self.vac_a.min_experience_years = 2
        self.vac_a.required_education_level = EducationLevel.BACHELORS
        self.vac_a.save()

        self.vac_b.min_experience_years = 2
        self.vac_b.required_education_level = EducationLevel.BACHELORS
        self.vac_b.save()

        pool_a = TalentPoolEntry.objects.create(
            company=self.comp_a, candidate_profile=shared_profile, needs_manual_review=True
        )
        PoolEntrySkill.objects.create(pool_entry=pool_a, skill=self.skill_py, source=SkillSource.PARSED)

        pool_b = TalentPoolEntry.objects.create(
            company=self.comp_b, candidate_profile=shared_profile, needs_manual_review=True
        )
        PoolEntrySkill.objects.create(pool_entry=pool_b, skill=self.skill_py, source=SkillSource.PARSED)

        from apps.matching.services import score_candidate_for_vacancy

        match_a_init = score_candidate_for_vacancy(shared_profile, self.vac_a, pool_entry=pool_a)
        app_a = Application.objects.create(
            company=self.comp_a,
            vacancy=self.vac_a,
            candidate_profile=shared_profile,
            talent_pool_entry=pool_a,
            status=ApplicationStatus.NEW,
            compatibility_score=match_a_init.overall_score,
            score_breakdown_json=match_a_init.to_dict(),
            matched_skills_json=match_a_init.matched_skills,
            missing_skills_json=match_a_init.missing_skills,
            needs_manual_review=match_a_init.needs_manual_review,
        )

        match_b_init = score_candidate_for_vacancy(shared_profile, self.vac_b, pool_entry=pool_b)
        app_b = Application.objects.create(
            company=self.comp_b,
            vacancy=self.vac_b,
            candidate_profile=shared_profile,
            talent_pool_entry=pool_b,
            status=ApplicationStatus.UNDER_REVIEW,
            compatibility_score=match_b_init.overall_score,
            score_breakdown_json=match_b_init.to_dict(),
            matched_skills_json=match_b_init.matched_skills,
            missing_skills_json=match_b_init.missing_skills,
            needs_manual_review=match_b_init.needs_manual_review,
        )

        # HR A verifies skills, experience, education, and clears manual review for Company A
        self.client.force_login(self.hr_a)
        res = self.client.post(
            reverse('candidates:recruiter_detail', args=[pool_a.pk]),
            {
                'verified_years_experience': '5',
                'verified_education_level': str(EducationLevel.BACHELORS),
                'verified_skills_csv': 'Python, Django, AWS',
                'mark_reviewed': 'on',
            },
        )
        self.assertEqual(res.status_code, 302)

        pool_a.refresh_from_db()
        pool_b.refresh_from_db()
        shared_profile.refresh_from_db()
        app_a.refresh_from_db()
        app_b.refresh_from_db()

        # Company A assessment updated
        self.assertEqual(float(app_a.compatibility_score), 100.0)
        self.assertFalse(app_a.needs_manual_review)
        self.assertFalse(pool_a.needs_manual_review)
        self.assertTrue(pool_a.review_verified)

        # Shared profile & Company B assessment strictly isolated and untouched
        self.assertIsNone(shared_profile.years_experience)
        self.assertIsNone(shared_profile.education_level)
        self.assertTrue(shared_profile.needs_manual_review)
        self.assertIsNone(pool_b.verified_years_experience)
        self.assertIsNone(pool_b.verified_education_level)
        self.assertTrue(pool_b.needs_manual_review)
        self.assertFalse(pool_b.review_verified)
        self.assertFalse(pool_b.skills_verified)
        self.assertEqual(
            list(pool_b.pool_skills.values_list('skill__slug', flat=True)),
            ['python'],
        )
        self.assertEqual(float(app_b.compatibility_score), float(match_b_init.overall_score))
        self.assertTrue(app_b.needs_manual_review)
        self.assertEqual(app_b.status, ApplicationStatus.UNDER_REVIEW)

        # Re-scoring Company B later still matches initial unverified assessment
        match_b_after = score_candidate_for_vacancy(shared_profile, self.vac_b, pool_entry=pool_b)
        self.assertEqual(match_b_after.overall_score, match_b_init.overall_score)
        self.assertTrue(match_b_after.needs_manual_review)

        # Talent pool manual review filter reflects company-isolated status
        self.client.force_login(self.hr_b)
        res_pool_b = self.client.get(reverse('candidates:talent_pool'), {'review': '1'})
        self.assertIn(pool_b, res_pool_b.context['entries'])

        self.client.force_login(self.hr_a)
        res_pool_a = self.client.get(reverse('candidates:talent_pool'), {'review': '1'})
        self.assertNotIn(pool_a, res_pool_a.context['entries'])


class VacancyEditRecalculationTests(TestCase):
    def setUp(self):
        self.comp_a = Company.objects.create(name='Vacancy Alpha')
        self.comp_b = Company.objects.create(name='Vacancy Beta')
        self.hr_a = User.objects.create_user(
            email='hra@vac.test', password='Password123!', full_name='HR A', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_a, company=self.comp_a, role=MembershipRole.HR_ADMIN)
        self.hr_b = User.objects.create_user(
            email='hrb@vac.test', password='Password123!', full_name='HR B', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_b, company=self.comp_b, role=MembershipRole.HR_ADMIN)

        self.skill_py = Skill.objects.create(name='Python', slug='python')
        self.skill_dj = Skill.objects.create(name='Django', slug='django')
        self.skill_docker = Skill.objects.create(name='Docker', slug='docker')

        self.profile = CandidateProfile.objects.create(
            full_name='Jane Dev',
            email='jane@vac.test',
            years_experience=3,
            education_level=EducationLevel.BACHELORS,
            consent_given=True,
        )
        ProfileSkill.objects.create(profile=self.profile, skill=self.skill_py, source=SkillSource.SELF_REPORTED)
        ProfileSkill.objects.create(profile=self.profile, skill=self.skill_dj, source=SkillSource.SELF_REPORTED)

        self.vac_a = JobVacancy.objects.create(
            company=self.comp_a,
            created_by=self.hr_a,
            title='Python Role',
            description='Build backend APIs',
            min_experience_years=2,
            required_education_level=EducationLevel.BACHELORS,
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)

        self.vac_b = JobVacancy.objects.create(
            company=self.comp_b,
            created_by=self.hr_b,
            title='Other Company Role',
            description='Other tenant role',
            min_experience_years=2,
            required_education_level=EducationLevel.BACHELORS,
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_b, skill=self.skill_py, is_required=True)

        self.pool_a = TalentPoolEntry.objects.create(company=self.comp_a, candidate_profile=self.profile)
        PoolEntrySkill.objects.create(pool_entry=self.pool_a, skill=self.skill_py, source=SkillSource.SELF_REPORTED)
        PoolEntrySkill.objects.create(pool_entry=self.pool_a, skill=self.skill_dj, source=SkillSource.SELF_REPORTED)

        from apps.matching.services import score_candidate_for_vacancy

        m_a = score_candidate_for_vacancy(self.profile, self.vac_a, pool_entry=self.pool_a)
        self.app_a = Application.objects.create(
            company=self.comp_a,
            vacancy=self.vac_a,
            candidate_profile=self.profile,
            talent_pool_entry=self.pool_a,
            status=ApplicationStatus.SHORTLISTED,
            compatibility_score=m_a.overall_score,
            score_breakdown_json=m_a.to_dict(),
            matched_skills_json=m_a.matched_skills,
            missing_skills_json=m_a.missing_skills,
            needs_manual_review=m_a.needs_manual_review,
        )
        self.app_b = Application.objects.create(
            company=self.comp_b,
            vacancy=self.vac_b,
            candidate_profile=self.profile,
            status=ApplicationStatus.UNDER_REVIEW,
            compatibility_score=100,
        )

    def test_vacancy_criteria_edit_recalculates_scores_and_preserves_pipeline_status(self):
        self.assertEqual(float(self.app_a.compatibility_score), 100.0)
        self.client.force_login(self.hr_a)

        res = self.client.post(
            reverse('vacancies:edit', args=[self.vac_a.pk]),
            {
                'title': 'Python Role',
                'department': 'Engineering',
                'location': 'Remote',
                'employment_type': self.vac_a.employment_type,
                'min_experience_years': '6',
                'required_education_level': str(EducationLevel.MASTERS),
                'required_education_field': '',
                'description': 'Build backend APIs',
                'required_skills_csv': 'Python, Docker',
                'preferred_skills_csv': 'Django',
            },
        )
        self.assertEqual(res.status_code, 302)

        self.app_a.refresh_from_db()
        self.app_b.refresh_from_db()
        self.assertEqual(self.app_a.status, ApplicationStatus.SHORTLISTED)
        self.assertLess(float(self.app_a.compatibility_score), 100.0)
        self.assertEqual(self.app_a.matched_skills_json, ['Python'])
        self.assertEqual(self.app_a.missing_skills_json, ['Docker'])
        self.assertIn('Docker', self.app_a.score_breakdown_json.get('missing_skills', []))
        self.assertIn('Matched 1/2 required skills', self.app_a.score_breakdown_json.get('explanation', ''))

        # Other company's application untouched
        self.assertEqual(float(self.app_b.compatibility_score), 100.0)
        self.assertEqual(self.app_b.status, ApplicationStatus.UNDER_REVIEW)

    def test_non_criteria_vacancy_edit_skips_unnecessary_recalculation(self):
        self.client.force_login(self.hr_a)
        with patch('apps.vacancies.views.recalculate_applications_for_vacancy') as mock_recalc:
            res = self.client.post(
                reverse('vacancies:edit', args=[self.vac_a.pk]),
                {
                    'title': 'Senior Python Role Updated Title',
                    'department': 'Core Platform',
                    'location': 'Hybrid',
                    'employment_type': self.vac_a.employment_type,
                    'min_experience_years': str(self.vac_a.min_experience_years),
                    'required_education_level': str(self.vac_a.required_education_level),
                    'required_education_field': 'CS',
                    'description': 'Updated prose description only',
                    'required_skills_csv': 'Python',
                    'preferred_skills_csv': '',
                },
            )
        self.assertEqual(res.status_code, 302)
        mock_recalc.assert_not_called()


class BulkResumeReuploadPipelinePreservationTests(TestCase):
    def setUp(self):
        self.comp_a = Company.objects.create(name='Upload Alpha')
        self.comp_b = Company.objects.create(name='Upload Beta')
        self.hr_a = User.objects.create_user(
            email='hra@upload.test', password='Password123!', full_name='HR A', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_a, company=self.comp_a, role=MembershipRole.HR_ADMIN)
        self.hr_b = User.objects.create_user(
            email='hrb@upload.test', password='Password123!', full_name='HR B', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_b, company=self.comp_b, role=MembershipRole.HR_ADMIN)

        self.skill_py = Skill.objects.create(name='Python', slug='python')
        self.skill_dj = Skill.objects.create(name='Django', slug='django')
        self.skill_aws = Skill.objects.create(name='AWS', slug='aws')

        self.vac_a = JobVacancy.objects.create(
            company=self.comp_a,
            created_by=self.hr_a,
            title='Platform Engineer',
            description='Platform backend',
            min_experience_years=3,
            required_education_level=EducationLevel.BACHELORS,
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_dj, is_required=True)

    def _run_upload_log(self, company, uploader, vacancy, filename, content_bytes, sha_hex):
        batch = UploadBatch.objects.create(
            company=company,
            vacancy=vacancy,
            uploaded_by=uploader,
            attestation_accepted=True,
            total_files=1,
            status=BatchStatus.PENDING,
        )
        log = ResumeProcessingLog.objects.create(
            batch=batch,
            company=company,
            original_filename=filename,
            file_size_bytes=len(content_bytes),
            sha256_hash=sha_hex,
            stored_file=SimpleUploadedFile(filename, content_bytes, content_type='application/pdf'),
        )
        from apps.resumes.tasks import process_single_resume_log

        status = process_single_resume_log(log.id)
        log.refresh_from_db()
        return status, log

    def test_reupload_updates_profile_and_score_without_resetting_pipeline_or_verified_data(self):
        pdf_v1 = b'%PDF-1.7\nResume v1'
        parsed_v1 = ParsedResumeData(
            full_name='Reupload Candidate',
            email='reupload@example.test',
            skills=['Python'],
            years_experience=None,
            education_level=EducationLevel.BACHELORS,
            needs_manual_review=True,
            review_flags=['missing_experience'],
        )
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', return_value=parsed_v1):
            st1, log1 = self._run_upload_log(self.comp_a, self.hr_a, self.vac_a, 'cv_v1.pdf', pdf_v1, 'sha_v1')

        self.assertEqual(st1, FileProcessingStatus.MANUAL_REVIEW_REQUIRED)
        profile = CandidateProfile.objects.get(email='reupload@example.test')
        pool_a = TalentPoolEntry.objects.get(company=self.comp_a, candidate_profile=profile)
        app_a = Application.objects.get(vacancy=self.vac_a, candidate_profile=profile)
        self.assertEqual(app_a.status, ApplicationStatus.NEW)

        # Recruiter verifies AWS skill & experience in Company A and moves candidate to SHORTLISTED
        pool_a.verified_years_experience = 5
        pool_a.review_verified = True
        pool_a.needs_manual_review = False
        pool_a.save()
        PoolEntrySkill.objects.create(pool_entry=pool_a, skill=self.skill_aws, source=SkillSource.RECRUITER_VERIFIED)
        app_a.status = ApplicationStatus.SHORTLISTED
        app_a.save(update_fields=['status'])

        # Company B also tracks the same candidate independently
        pool_b = TalentPoolEntry.objects.create(company=self.comp_b, candidate_profile=profile, needs_manual_review=True)

        # Re-upload v2 PDF with uppercase email, added Django skill, and parsed experience
        pdf_v2 = b'%PDF-1.7\nResume v2 updated'
        parsed_v2 = ParsedResumeData(
            full_name='Reupload Candidate',
            email='REUPLOAD@example.test',
            skills=['Python', 'Django'],
            years_experience=4.0,
            education_level=EducationLevel.BACHELORS,
            needs_manual_review=False,
        )
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', return_value=parsed_v2):
            st2, log2 = self._run_upload_log(self.comp_a, self.hr_a, self.vac_a, 'cv_v2.pdf', pdf_v2, 'sha_v2')

        self.assertEqual(st2, FileProcessingStatus.COMPLETED)
        self.assertEqual(Application.objects.filter(vacancy=self.vac_a, candidate_profile=profile).count(), 1)
        app_a.refresh_from_db()
        pool_a.refresh_from_db()
        pool_b.refresh_from_db()

        self.assertEqual(app_a.status, ApplicationStatus.SHORTLISTED)
        self.assertEqual(float(app_a.compatibility_score), 100.0)
        self.assertTrue(
            PoolEntrySkill.objects.filter(
                pool_entry=pool_a, skill=self.skill_aws, source=SkillSource.RECRUITER_VERIFIED
            ).exists()
        )
        self.assertEqual(float(pool_a.verified_years_experience), 5.0)
        self.assertTrue(pool_a.review_verified)
        self.assertTrue(pool_b.needs_manual_review)
        self.assertIsNone(pool_b.verified_years_experience)

    def test_failed_resume_processing_does_not_create_inconsistent_records(self):
        bad_bytes = b'NOT_A_PDF_HEADER'
        st, log = self._run_upload_log(self.comp_a, self.hr_a, self.vac_a, 'corrupt.pdf', bad_bytes, 'sha_bad')
        self.assertEqual(st, FileProcessingStatus.FAILED)
        self.assertEqual(log.error_code, 'CORRUPT_PDF')
        self.assertIsNone(log.candidate_profile)
        self.assertIsNone(log.talent_pool_entry)
        self.assertFalse(Application.objects.filter(vacancy=self.vac_a).exists())


class TalentPoolVacancyAssignmentTests(TestCase):
    def setUp(self):
        self.comp_a = Company.objects.create(name='Assign Alpha')
        self.comp_b = Company.objects.create(name='Assign Beta')
        self.hr_a = User.objects.create_user(
            email='hra@assign.test', password='Password123!', full_name='HR A', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_a, company=self.comp_a, role=MembershipRole.HR_ADMIN)
        self.hr_b = User.objects.create_user(
            email='hrb@assign.test', password='Password123!', full_name='HR B', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_b, company=self.comp_b, role=MembershipRole.HR_ADMIN)
        self.cand_user = User.objects.create_user(
            email='cand@assign.test', password='Password123!', full_name='Cand', role=UserRole.CANDIDATE
        )

        self.skill_py = Skill.objects.create(name='Python', slug='python')
        self.skill_aws = Skill.objects.create(name='AWS', slug='aws')

        self.profile = CandidateProfile.objects.create(
            full_name='General Pool Candidate',
            email='poolcand@assign.test',
            years_experience=1,
            education_level=EducationLevel.HIGH_SCHOOL,
            needs_manual_review=True,
        )
        ProfileSkill.objects.create(profile=self.profile, skill=self.skill_py, source=SkillSource.PARSED)

        # General talent pool entry with recruiter-verified attributes (Bug #2)
        self.pool_a = TalentPoolEntry.objects.create(
            company=self.comp_a,
            candidate_profile=self.profile,
            verified_years_experience=5,
            verified_education_level=EducationLevel.BACHELORS,
            review_verified=True,
            needs_manual_review=False,
        )
        PoolEntrySkill.objects.create(pool_entry=self.pool_a, skill=self.skill_py, source=SkillSource.PARSED)
        PoolEntrySkill.objects.create(pool_entry=self.pool_a, skill=self.skill_aws, source=SkillSource.RECRUITER_VERIFIED)

        self.vac_a = JobVacancy.objects.create(
            company=self.comp_a,
            created_by=self.hr_a,
            title='Alpha Cloud Dev',
            description='Python + AWS',
            min_experience_years=3,
            required_education_level=EducationLevel.BACHELORS,
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_aws, is_required=True)

        self.vac_a_closed = JobVacancy.objects.create(
            company=self.comp_a,
            created_by=self.hr_a,
            title='Closed Alpha Role',
            description='Closed',
            status=VacancyStatus.CLOSED,
        )
        VacancySkill.objects.create(vacancy=self.vac_a_closed, skill=self.skill_py, is_required=True)

        self.vac_b = JobVacancy.objects.create(
            company=self.comp_b,
            created_by=self.hr_b,
            title='Beta Secret Role',
            description='Beta only',
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_b, skill=self.skill_py, is_required=True)

    def test_detail_shows_only_active_company_open_vacancies_and_assigns_with_verified_score(self):
        self.client.force_login(self.hr_a)
        detail_res = self.client.get(reverse('candidates:recruiter_detail', args=[self.pool_a.pk]))
        self.assertEqual(detail_res.status_code, 200)
        vacancies_shown = list(detail_res.context['assignable_vacancies'])
        self.assertIn(self.vac_a, vacancies_shown)
        self.assertNotIn(self.vac_a_closed, vacancies_shown)
        self.assertNotIn(self.vac_b, vacancies_shown)

        assign_res = self.client.post(
            reverse('candidates:assign_vacancy', args=[self.pool_a.pk]),
            {'vacancy_id': str(self.vac_a.pk)},
            follow=True,
        )
        self.assertEqual(assign_res.status_code, 200)
        app = Application.objects.get(vacancy=self.vac_a, candidate_profile=self.profile)
        self.assertEqual(app.company, self.comp_a)
        self.assertEqual(app.talent_pool_entry, self.pool_a)
        self.assertEqual(app.status, ApplicationStatus.NEW)
        self.assertEqual(float(app.compatibility_score), 100.0)
        self.assertFalse(app.needs_manual_review)
        self.assertTrue(
            AuditLog.objects.filter(
                company=self.comp_a,
                action=AuditAction.CANDIDATE_ASSIGNED,
                target_id=str(app.pk),
            ).exists()
        )

        # Duplicate assignment prevented
        dup_res = self.client.post(
            reverse('candidates:assign_vacancy', args=[self.pool_a.pk]),
            {'vacancy_id': str(self.vac_a.pk)},
            follow=True,
        )
        self.assertEqual(dup_res.status_code, 200)
        self.assertContains(dup_res, 'already assigned')
        self.assertEqual(Application.objects.filter(vacancy=self.vac_a, candidate_profile=self.profile).count(), 1)

    def test_assignment_blocks_invalid_closed_cross_company_and_unauthorized_requests(self):
        self.client.force_login(self.hr_a)
        # Missing / non-numeric vacancy
        bad_res = self.client.post(
            reverse('candidates:assign_vacancy', args=[self.pool_a.pk]),
            {'vacancy_id': ''},
            follow=True,
        )
        self.assertEqual(bad_res.status_code, 200)
        self.assertContains(bad_res, 'select a valid vacancy')

        # Closed vacancy
        closed_res = self.client.post(
            reverse('candidates:assign_vacancy', args=[self.pool_a.pk]),
            {'vacancy_id': str(self.vac_a_closed.pk)},
            follow=True,
        )
        self.assertEqual(closed_res.status_code, 200)
        self.assertContains(closed_res, 'closed vacancy')

        # Cross-company vacancy
        cross_vac_res = self.client.post(
            reverse('candidates:assign_vacancy', args=[self.pool_a.pk]),
            {'vacancy_id': str(self.vac_b.pk)},
        )
        self.assertEqual(cross_vac_res.status_code, 404)

        # Cross-company recruiter targeting Alpha pool entry
        self.client.force_login(self.hr_b)
        cross_pool_res = self.client.post(
            reverse('candidates:assign_vacancy', args=[self.pool_a.pk]),
            {'vacancy_id': str(self.vac_b.pk)},
        )
        self.assertEqual(cross_pool_res.status_code, 404)

        # Candidate role denied
        self.client.force_login(self.cand_user)
        cand_res = self.client.post(
            reverse('candidates:assign_vacancy', args=[self.pool_a.pk]),
            {'vacancy_id': str(self.vac_a.pk)},
        )
        self.assertEqual(cand_res.status_code, 403)
        self.assertFalse(Application.objects.filter(candidate_profile=self.profile).exists())


class CompanyNameValidationTests(TestCase):
    def setUp(self):
        self.existing = Company.objects.create(name='Acme Labs')
        self.hr = User.objects.create_user(
            email='admin@acme.test', password='Password123!', full_name='Acme Admin', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr, company=self.existing, role=MembershipRole.HR_ADMIN)
        self.other = Company.objects.create(name='Orion Systems')

    def _reg_payload(self, company_name, email='new@founder.test'):
        return {
            'full_name': 'Founder Name',
            'email': email,
            'company_name': company_name,
            'industry': 'Tech',
            'password': 'StrongPassword2026!',
            'confirm_password': 'StrongPassword2026!',
        }

    def test_rejects_empty_whitespace_and_case_insensitive_duplicate_company_names(self):
        for bad_name in ('', '   ', '\u00a0\t  ', 'acme labs', '  ACME   LABS  '):
            res = self.client.post(
                reverse('accounts:register_recruiter'),
                self._reg_payload(bad_name, email='unique1@founder.test'),
            )
            self.assertEqual(res.status_code, 200)
            self.assertTrue(res.context['form'].errors.get('company_name'))
            self.assertFalse(User.objects.filter(email='unique1@founder.test').exists())

    def test_enforces_180_char_max_and_valid_normalized_registration(self):
        too_long = 'A' * 181
        long_res = self.client.post(
            reverse('accounts:register_recruiter'),
            self._reg_payload(too_long, email='long@founder.test'),
        )
        self.assertEqual(long_res.status_code, 200)
        self.assertTrue(long_res.context['form'].errors.get('company_name'))

        max_name = 'B' * 180
        ok_res = self.client.post(
            reverse('accounts:register_recruiter'),
            self._reg_payload(max_name, email='max180@founder.test'),
        )
        self.assertRedirects(ok_res, reverse('core:dashboard'))
        created_company = Company.objects.get(name=max_name)
        created_user = User.objects.get(email='max180@founder.test')
        self.assertTrue(
            Membership.objects.filter(
                user=created_user, company=created_company, role=MembershipRole.HR_ADMIN, is_active=True
            ).exists()
        )

    def test_concurrent_integrity_error_handled_without_500_or_orphan_user(self):
        from django.db import IntegrityError

        with patch('apps.accounts.views.Company.objects.create', side_effect=IntegrityError('duplicate')):
            res = self.client.post(
                reverse('accounts:register_recruiter'),
                self._reg_payload('Concurrent Co', email='race@founder.test'),
            )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.context['form'].errors)
        self.assertFalse(User.objects.filter(email='race@founder.test').exists())

    def test_company_workspace_rename_validates_empty_duplicate_and_max_length(self):
        self.client.force_login(self.hr)
        for bad_name in ('   ', 'orion systems', 'X' * 181):
            res = self.client.post(
                reverse('companies:update_company'),
                {'name': bad_name, 'industry': 'SaaS'},
                follow=True,
            )
            self.assertEqual(res.status_code, 200)
            self.existing.refresh_from_db()
            self.assertEqual(self.existing.name, 'Acme Labs')

        good_res = self.client.post(
            reverse('companies:update_company'),
            {'name': '  Acme   Labs   International  ', 'industry': 'SaaS'},
            follow=True,
        )
        self.assertEqual(good_res.status_code, 200)
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.name, 'Acme Labs International')


class CeleryRedisReliabilityTests(TestCase):
    def setUp(self):
        self.comp_a = Company.objects.create(name='Queue Alpha')
        self.comp_b = Company.objects.create(name='Queue Beta')

        self.hr_a = User.objects.create_user(
            email='hra@queue.test', password='Password123!', full_name='HR Alpha', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_a, company=self.comp_a, role=MembershipRole.HR_ADMIN)

        self.hr_b = User.objects.create_user(
            email='hrb@queue.test', password='Password123!', full_name='HR Beta', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_b, company=self.comp_b, role=MembershipRole.HR_ADMIN)

        self.cand_user = User.objects.create_user(
            email='cand@queue.test', password='Password123!', full_name='Cand Queue', role=UserRole.CANDIDATE
        )

        self.skill_py = Skill.objects.create(name='Python', slug='python')
        self.skill_dj = Skill.objects.create(name='Django', slug='django')
        self.skill_aws = Skill.objects.create(name='AWS', slug='aws')

        self.vac_a = JobVacancy.objects.create(
            company=self.comp_a,
            created_by=self.hr_a,
            title='Async Platform Engineer',
            description='Celery & Python backend',
            min_experience_years=2,
            required_education_level=EducationLevel.BACHELORS,
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_dj, is_required=True)

        self._prev_eager = celery_app.conf.task_always_eager
        self._prev_propagates = celery_app.conf.task_eager_propagates

    def tearDown(self):
        celery_app.conf.task_always_eager = self._prev_eager
        celery_app.conf.task_eager_propagates = self._prev_propagates
        super().tearDown()

    def _enable_eager(self):
        celery_app.conf.task_always_eager = True
        celery_app.conf.task_eager_propagates = True

    def _make_batch_and_log(self, filename='resume.pdf', content=b'%PDF-1.7\nValid resume', sha='sha_test', status=FileProcessingStatus.PENDING, retry_count=0):
        batch = UploadBatch.objects.create(
            company=self.comp_a,
            vacancy=self.vac_a,
            uploaded_by=self.hr_a,
            attestation_accepted=True,
            total_files=1,
            status=BatchStatus.PENDING,
        )
        log = ResumeProcessingLog.objects.create(
            batch=batch,
            company=self.comp_a,
            original_filename=filename,
            file_size_bytes=len(content),
            sha256_hash=sha,
            stored_file=SimpleUploadedFile(filename, content, content_type='application/pdf'),
            status=status,
            retry_count=retry_count,
        )
        return batch, log

    def test_celery_configuration_and_beat_schedule(self):
        self.assertTrue(celery_app.conf.task_acks_late)
        self.assertTrue(celery_app.conf.task_reject_on_worker_lost)
        self.assertEqual(celery_app.conf.worker_prefetch_multiplier, 1)
        self.assertEqual(celery_app.conf.task_soft_time_limit, 60)
        self.assertEqual(celery_app.conf.task_time_limit, 90)
        self.assertIn('recover-stale-resume-processing-every-5m', celery_app.conf.beat_schedule)
        self.assertEqual(
            celery_app.conf.beat_schedule['recover-stale-resume-processing-every-5m']['task'],
            'apps.resumes.tasks.recover_stale_processing_batches_task',
        )

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_bulk_upload_dispatches_per_file_celery_tasks_and_completes_batch(self):
        self._enable_eager()
        self.client.force_login(self.hr_a)
        pdf_1 = SimpleUploadedFile('alice.pdf', b'%PDF-1.7\nAlice Resume', content_type='application/pdf')
        pdf_2 = SimpleUploadedFile('bob.pdf', b'%PDF-1.7\nBob Resume', content_type='application/pdf')

        parsed_list = [
            ParsedResumeData(
                full_name='Alice Dev',
                email='alice@queue.test',
                skills=['Python', 'Django'],
                years_experience=4.0,
                education_level=EducationLevel.BACHELORS,
            ),
            ParsedResumeData(
                full_name='Bob Dev',
                email='bob@queue.test',
                skills=['Python'],
                years_experience=3.0,
                education_level=EducationLevel.BACHELORS,
            ),
        ]
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', side_effect=parsed_list):
            res = self.client.post(
                reverse('resumes:bulk_upload'),
                {
                    'vacancy_id': str(self.vac_a.pk),
                    'attestation_accepted': 'on',
                    'resumes': [pdf_1, pdf_2],
                },
            )
        self.assertEqual(res.status_code, 302)
        batch = UploadBatch.objects.filter(company=self.comp_a).latest('created_at')
        self.assertEqual(batch.status, BatchStatus.COMPLETED)
        self.assertEqual(batch.total_files, 2)
        self.assertEqual(batch.processed_files, 2)
        self.assertEqual(batch.successful_files, 2)
        self.assertEqual(batch.failed_files, 0)
        self.assertEqual(batch.pending_files, 0)
        self.assertEqual(batch.processing_files, 0)
        self.assertEqual(batch.dispatch_error, '')

        api_res = self.client.get(reverse('resumes:batch_status_api', args=[batch.id]))
        self.assertEqual(api_res.status_code, 200)
        payload = api_res.json()
        self.assertEqual(payload['pending_files'], 0)
        self.assertEqual(payload['processing_files'], 0)
        self.assertEqual(payload['successful_files'], 2)
        self.assertEqual(Application.objects.filter(vacancy=self.vac_a).count(), 2)

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        SKILLMATCH_RESUME_MAX_RETRIES=3,
        SKILLMATCH_RESUME_RETRY_BACKOFF_BASE=10,
    )
    def test_transient_failure_retries_with_exponential_backoff_and_succeeds(self):
        batch, log = self._make_batch_and_log('transient.pdf', b'%PDF-1.7\nTransient CV', 'sha_trans')

        # 1. Verify exponential backoff countdown calculation on retry dispatch
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', side_effect=TransientResumeError('DB lock timeout')):
            with patch.object(process_single_resume_task, 'retry', side_effect=Retry('backoff')) as mock_retry:
                with self.assertRaises(Retry):
                    process_single_resume_task(log.id)
                mock_retry.assert_called_once()
                self.assertEqual(mock_retry.call_args.kwargs['countdown'], 10)
                self.assertEqual(mock_retry.call_args.kwargs['max_retries'], 3)

        log.refresh_from_db()
        self.assertEqual(log.status, FileProcessingStatus.PENDING)
        self.assertEqual(log.retry_count, 1)
        self.assertEqual(log.error_code, 'TRANSIENT_RETRY')
        self.assertIsNone(log.processing_started_at)

        # 2. Verify transient error -> Retry -> redelivery succeeds and completes batch cleanly
        batch2, log2 = self._make_batch_and_log('transient2.pdf', b'%PDF-1.7\nTransient CV 2', 'sha_trans2')
        self._enable_eager()
        parsed_ok = ParsedResumeData(
            full_name='Recovered Candidate',
            email='recovered@queue.test',
            skills=['Python', 'Django'],
            years_experience=4.0,
            education_level=EducationLevel.BACHELORS,
        )
        with patch(
            'apps.resumes.tasks.parse_resume_pdf_bytes',
            side_effect=[TransientResumeError('Temporary IO stall'), parsed_ok],
        ):
            with self.assertRaises(Retry) as retry_ctx:
                process_single_resume_task.apply(args=[log2.id], retries=0, throw=True)
            self.assertIn('10s', str(retry_ctx.exception))

            log2.refresh_from_db()
            self.assertEqual(log2.status, FileProcessingStatus.PENDING)
            self.assertEqual(log2.retry_count, 1)

            result = process_single_resume_task.apply(args=[log2.id], retries=1, throw=True)
        self.assertEqual(result.get(), FileProcessingStatus.COMPLETED)

        log2.refresh_from_db()
        batch2.refresh_from_db()
        self.assertEqual(log2.status, FileProcessingStatus.COMPLETED)
        self.assertEqual(log2.retry_count, 1)
        self.assertEqual(log2.error_code, '')
        self.assertEqual(batch2.status, BatchStatus.COMPLETED)
        self.assertEqual(batch2.successful_files, 1)
        self.assertEqual(batch2.failed_files, 0)

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        SKILLMATCH_RESUME_MAX_RETRIES=2,
        SKILLMATCH_RESUME_RETRY_BACKOFF_BASE=5,
    )
    def test_max_retries_exhaustion_marks_failed_and_preserves_siblings(self):
        self._enable_eager()
        batch = UploadBatch.objects.create(
            company=self.comp_a,
            vacancy=self.vac_a,
            uploaded_by=self.hr_a,
            attestation_accepted=True,
            total_files=2,
            status=BatchStatus.PROCESSING,
        )
        good_log = ResumeProcessingLog.objects.create(
            batch=batch,
            company=self.comp_a,
            original_filename='good.pdf',
            file_size_bytes=200,
            sha256_hash='sha_good_sib',
            stored_file=SimpleUploadedFile('good.pdf', b'%PDF-1.7\nGood CV', content_type='application/pdf'),
        )
        flaky_log = ResumeProcessingLog.objects.create(
            batch=batch,
            company=self.comp_a,
            original_filename='flaky.pdf',
            file_size_bytes=200,
            sha256_hash='sha_flaky_sib',
            stored_file=SimpleUploadedFile('flaky.pdf', b'%PDF-1.7\nFlaky CV', content_type='application/pdf'),
        )

        good_parsed = ParsedResumeData(
            full_name='Good Sibling',
            email='sibling@queue.test',
            skills=['Python', 'Django'],
            years_experience=3.0,
            education_level=EducationLevel.BACHELORS,
        )
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', return_value=good_parsed):
            process_single_resume_task.delay(good_log.id)

        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', side_effect=OperationalError('MySQL gone away')):
            with self.assertRaises(Retry) as r0:
                process_single_resume_task.apply(args=[flaky_log.id], retries=0, throw=True)
            self.assertIn('5s', str(r0.exception))

            with self.assertRaises(Retry) as r1:
                process_single_resume_task.apply(args=[flaky_log.id], retries=1, throw=True)
            self.assertIn('10s', str(r1.exception))

            exhausted_result = process_single_resume_task.apply(args=[flaky_log.id], retries=2, throw=True)
        self.assertEqual(exhausted_result.get(), FileProcessingStatus.FAILED)

        good_log.refresh_from_db()
        flaky_log.refresh_from_db()
        batch.refresh_from_db()

        self.assertEqual(good_log.status, FileProcessingStatus.COMPLETED)
        self.assertEqual(flaky_log.status, FileProcessingStatus.FAILED)
        self.assertEqual(flaky_log.error_code, 'MAX_RETRIES_EXCEEDED')
        self.assertEqual(flaky_log.retry_count, 2)
        self.assertIsNone(flaky_log.processing_started_at)
        self.assertEqual(batch.status, BatchStatus.PARTIAL)
        self.assertEqual(batch.successful_files, 1)
        self.assertEqual(batch.failed_files, 1)
        self.assertEqual(batch.processed_files, 2)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_permanent_pdf_error_not_retried_and_soft_timeout_handled(self):
        self._enable_eager()
        batch1, bad_log = self._make_batch_and_log('corrupt.pdf', b'NOT_A_PDF', 'sha_corrupt')
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes') as mock_parse:
            process_single_resume_task.delay(bad_log.id)
        mock_parse.assert_not_called()

        bad_log.refresh_from_db()
        batch1.refresh_from_db()
        self.assertEqual(bad_log.status, FileProcessingStatus.FAILED)
        self.assertEqual(bad_log.error_code, 'CORRUPT_PDF')
        self.assertEqual(bad_log.retry_count, 0)
        self.assertEqual(batch1.status, BatchStatus.FAILED)

        batch2, slow_log = self._make_batch_and_log('slow.pdf', b'%PDF-1.7\nSlow CV', 'sha_slow')
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', side_effect=SoftTimeLimitExceeded()) as mock_slow:
            process_single_resume_task.delay(slow_log.id)
        self.assertEqual(mock_slow.call_count, 1)

        slow_log.refresh_from_db()
        batch2.refresh_from_db()
        self.assertEqual(slow_log.status, FileProcessingStatus.FAILED)
        self.assertEqual(slow_log.error_code, 'TASK_TIMEOUT')
        self.assertEqual(slow_log.retry_count, 0)
        self.assertIsNone(slow_log.processing_started_at)
        self.assertEqual(batch2.status, BatchStatus.FAILED)

    def test_duplicate_dispatch_and_concurrent_processing_idempotency(self):
        batch, log = self._make_batch_and_log('dup.pdf', b'%PDF-1.7\nDup CV', 'sha_dup_guard')
        parsed_ok = ParsedResumeData(
            full_name='Idempotent Candidate',
            email='idem@queue.test',
            skills=['Python'],
            years_experience=3.0,
            education_level=EducationLevel.BACHELORS,
        )
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', return_value=parsed_ok) as mock_parse:
            st1 = process_single_resume_log(log.id)
            st2 = process_single_resume_log(log.id)
        self.assertEqual(st1, FileProcessingStatus.COMPLETED)
        self.assertEqual(st2, FileProcessingStatus.COMPLETED)
        self.assertEqual(mock_parse.call_count, 1)
        self.assertEqual(Application.objects.filter(vacancy=self.vac_a).count(), 1)

        # Actively processing log is skipped safely without concurrent double execution
        _, busy_log = self._make_batch_and_log(
            'busy.pdf', b'%PDF-1.7\nBusy CV', 'sha_busy_guard', status=FileProcessingStatus.PROCESSING
        )
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes') as mock_busy_parse:
            st_busy = process_single_resume_log(busy_log.id)
        self.assertEqual(st_busy, FileProcessingStatus.PROCESSING)
        mock_busy_parse.assert_not_called()

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_broker_unavailable_records_dispatch_error_without_sync_fallback_and_recovers(self):
        self.client.force_login(self.hr_a)
        pdf = SimpleUploadedFile('outage.pdf', b'%PDF-1.7\nOutage Resume', content_type='application/pdf')

        with patch('apps.resumes.tasks.process_single_resume_task.delay', side_effect=ConnectionError('Redis down')):
            with patch('apps.resumes.tasks.parse_resume_pdf_bytes') as mock_parse:
                res = self.client.post(
                    reverse('resumes:bulk_upload'),
                    {
                        'vacancy_id': str(self.vac_a.pk),
                        'attestation_accepted': 'on',
                        'resumes': [pdf],
                    },
                )
        # No synchronous fallback during HTTP request
        mock_parse.assert_not_called()
        self.assertEqual(res.status_code, 302)

        batch = UploadBatch.objects.filter(company=self.comp_a).latest('created_at')
        self.assertEqual(batch.status, BatchStatus.PENDING)
        self.assertIn('unavailable', batch.dispatch_error.lower())
        log = batch.logs.get()
        self.assertEqual(log.status, FileProcessingStatus.PENDING)
        self.assertTrue(bool(log.stored_file))

        detail_res = self.client.get(reverse('resumes:batch_detail', args=[batch.id]))
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, 'Retry Queue Dispatch')

        # Once Redis returns, Retry Queue Dispatch completes the preserved upload
        self._enable_eager()
        parsed_ok = ParsedResumeData(
            full_name='Outage Recovered',
            email='outage@queue.test',
            skills=['Python', 'Django'],
            years_experience=4.0,
            education_level=EducationLevel.BACHELORS,
        )
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', return_value=parsed_ok):
            retry_res = self.client.post(reverse('resumes:retry_batch_dispatch', args=[batch.id]))
        self.assertEqual(retry_res.status_code, 302)

        batch.refresh_from_db()
        log.refresh_from_db()
        self.assertEqual(batch.dispatch_error, '')
        self.assertEqual(batch.status, BatchStatus.COMPLETED)
        self.assertEqual(log.status, FileProcessingStatus.COMPLETED)

    @override_settings(
        CELERY_TASK_ALWAYS_EAGER=True,
        SKILLMATCH_RESUME_MAX_RETRIES=3,
        SKILLMATCH_STALE_PROCESSING_SECONDS=120,
    )
    def test_stale_processing_recovery_ignores_active_tasks_and_recovers_stalled_ones(self):
        self._enable_eager()
        now = timezone.now()
        batch = UploadBatch.objects.create(
            company=self.comp_a,
            vacancy=self.vac_a,
            uploaded_by=self.hr_a,
            attestation_accepted=True,
            total_files=3,
            status=BatchStatus.PROCESSING,
        )
        stale_log = ResumeProcessingLog.objects.create(
            batch=batch,
            company=self.comp_a,
            original_filename='stale.pdf',
            file_size_bytes=120,
            sha256_hash='sha_stale_1',
            stored_file=SimpleUploadedFile('stale.pdf', b'%PDF-1.7\nStale', content_type='application/pdf'),
            status=FileProcessingStatus.PROCESSING,
            processing_started_at=now - timedelta(seconds=600),
            retry_count=0,
        )
        exhausted_log = ResumeProcessingLog.objects.create(
            batch=batch,
            company=self.comp_a,
            original_filename='exhausted.pdf',
            file_size_bytes=120,
            sha256_hash='sha_stale_2',
            stored_file=SimpleUploadedFile('exhausted.pdf', b'%PDF-1.7\nExhausted', content_type='application/pdf'),
            status=FileProcessingStatus.PROCESSING,
            processing_started_at=now - timedelta(seconds=600),
            retry_count=3,
        )
        active_log = ResumeProcessingLog.objects.create(
            batch=batch,
            company=self.comp_a,
            original_filename='active.pdf',
            file_size_bytes=120,
            sha256_hash='sha_active_1',
            stored_file=SimpleUploadedFile('active.pdf', b'%PDF-1.7\nActive', content_type='application/pdf'),
            status=FileProcessingStatus.PROCESSING,
            processing_started_at=now - timedelta(seconds=15),
            retry_count=0,
        )

        parsed_ok = ParsedResumeData(
            full_name='Recovered Stale',
            email='stale@queue.test',
            skills=['Python'],
            years_experience=2.0,
            education_level=EducationLevel.BACHELORS,
        )
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', return_value=parsed_ok):
            summary = recover_stale_processing_logs(batch=batch, re_dispatch=True)

        self.assertEqual(summary['recovered'], 1)
        self.assertEqual(summary['exhausted'], 1)

        stale_log.refresh_from_db()
        exhausted_log.refresh_from_db()
        active_log.refresh_from_db()
        batch.refresh_from_db()

        self.assertEqual(stale_log.status, FileProcessingStatus.COMPLETED)
        self.assertEqual(stale_log.retry_count, 1)
        self.assertEqual(exhausted_log.status, FileProcessingStatus.FAILED)
        self.assertEqual(exhausted_log.error_code, 'STALE_MAX_RETRIES')
        self.assertEqual(active_log.status, FileProcessingStatus.PROCESSING)
        self.assertEqual(batch.status, BatchStatus.PROCESSING)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_individual_and_batch_retry_preserve_pipeline_status_and_verified_skills(self):
        self._enable_eager()
        self.client.force_login(self.hr_a)

        profile = CandidateProfile.objects.create(
            full_name='Verified Candidate',
            email='verified@queue.test',
            years_experience=1,
            education_level=EducationLevel.HIGH_SCHOOL,
        )
        ProfileSkill.objects.create(profile=profile, skill=self.skill_py, source=SkillSource.PARSED)

        pool_a = TalentPoolEntry.objects.create(
            company=self.comp_a,
            candidate_profile=profile,
            verified_years_experience=6,
            verified_education_level=EducationLevel.BACHELORS,
            review_verified=True,
            needs_manual_review=False,
        )
        PoolEntrySkill.objects.create(pool_entry=pool_a, skill=self.skill_py, source=SkillSource.PARSED)
        PoolEntrySkill.objects.create(pool_entry=pool_a, skill=self.skill_aws, source=SkillSource.RECRUITER_VERIFIED)

        pool_b = TalentPoolEntry.objects.create(
            company=self.comp_b,
            candidate_profile=profile,
            needs_manual_review=True,
        )

        existing_app = Application.objects.create(
            company=self.comp_a,
            vacancy=self.vac_a,
            candidate_profile=profile,
            talent_pool_entry=pool_a,
            status=ApplicationStatus.SHORTLISTED,
            compatibility_score=50.0,
        )

        batch = UploadBatch.objects.create(
            company=self.comp_a,
            vacancy=self.vac_a,
            uploaded_by=self.hr_a,
            attestation_accepted=True,
            total_files=2,
            processed_files=2,
            successful_files=1,
            failed_files=1,
            status=BatchStatus.PARTIAL,
        )
        done_log = ResumeProcessingLog.objects.create(
            batch=batch,
            company=self.comp_a,
            original_filename='already_done.pdf',
            file_size_bytes=150,
            sha256_hash='sha_done_keep',
            stored_file=SimpleUploadedFile('already_done.pdf', b'%PDF-1.7\nDone', content_type='application/pdf'),
            status=FileProcessingStatus.COMPLETED,
        )
        failed_log = ResumeProcessingLog.objects.create(
            batch=batch,
            company=self.comp_a,
            original_filename='retry_me.pdf',
            file_size_bytes=150,
            sha256_hash='sha_retry_me',
            stored_file=SimpleUploadedFile('retry_me.pdf', b'%PDF-1.7\nRetry Me', content_type='application/pdf'),
            status=FileProcessingStatus.FAILED,
            error_code='MAX_RETRIES_EXCEEDED',
            error_message='Earlier outage',
            retry_count=3,
        )

        parsed_retry = ParsedResumeData(
            full_name='Verified Candidate',
            email='verified@queue.test',
            skills=['Python', 'Django'],
            years_experience=4.0,
            education_level=EducationLevel.BACHELORS,
        )
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', return_value=parsed_retry) as mock_parse:
            res = self.client.post(reverse('resumes:retry_single_log', args=[failed_log.id]))
        self.assertEqual(res.status_code, 302)
        self.assertEqual(mock_parse.call_count, 1)

        done_log.refresh_from_db()
        failed_log.refresh_from_db()
        batch.refresh_from_db()
        existing_app.refresh_from_db()
        pool_a.refresh_from_db()
        pool_b.refresh_from_db()

        self.assertEqual(done_log.status, FileProcessingStatus.COMPLETED)
        self.assertEqual(failed_log.status, FileProcessingStatus.COMPLETED)
        self.assertEqual(batch.status, BatchStatus.COMPLETED)
        self.assertEqual(batch.successful_files, 2)
        self.assertEqual(batch.failed_files, 0)
        self.assertEqual(existing_app.status, ApplicationStatus.SHORTLISTED)
        self.assertEqual(float(existing_app.compatibility_score), 100.0)
        self.assertTrue(
            PoolEntrySkill.objects.filter(
                pool_entry=pool_a, skill=self.skill_aws, source=SkillSource.RECRUITER_VERIFIED
            ).exists()
        )
        self.assertEqual(float(pool_a.verified_years_experience), 6.0)
        self.assertIsNone(pool_b.verified_years_experience)
        self.assertTrue(pool_b.needs_manual_review)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_retry_and_recovery_cross_company_and_role_authorization(self):
        self._enable_eager()
        batch, log = self._make_batch_and_log(
            'auth.pdf', b'%PDF-1.7\nAuth', 'sha_auth', status=FileProcessingStatus.FAILED
        )

        # Cross-company recruiter blocked with 404 on every endpoint
        self.client.force_login(self.hr_b)
        self.assertEqual(self.client.get(reverse('resumes:batch_status_api', args=[batch.id])).status_code, 404)
        self.assertEqual(self.client.post(reverse('resumes:retry_single_log', args=[log.id])).status_code, 404)
        self.assertEqual(self.client.post(reverse('resumes:retry_failed_batch', args=[batch.id])).status_code, 404)
        self.assertEqual(self.client.post(reverse('resumes:retry_batch_dispatch', args=[batch.id])).status_code, 404)
        self.assertEqual(self.client.post(reverse('resumes:recover_stale_batch', args=[batch.id])).status_code, 404)

        # Candidate role blocked with 403
        self.client.force_login(self.cand_user)
        self.assertEqual(self.client.post(reverse('resumes:retry_single_log', args=[log.id])).status_code, 403)
        self.assertEqual(self.client.post(reverse('resumes:retry_failed_batch', args=[batch.id])).status_code, 403)

        # POST-only endpoints reject GET from authorized recruiter
        self.client.force_login(self.hr_a)
        self.assertEqual(self.client.get(reverse('resumes:retry_single_log', args=[log.id])).status_code, 405)
        self.assertEqual(self.client.get(reverse('resumes:retry_failed_batch', args=[batch.id])).status_code, 405)
        self.assertEqual(self.client.get(reverse('resumes:retry_batch_dispatch', args=[batch.id])).status_code, 405)
        self.assertEqual(self.client.get(reverse('resumes:recover_stale_batch', args=[batch.id])).status_code, 405)

        # Batch-level Retry Failed works for authorized Company A recruiter
        parsed_ok = ParsedResumeData(
            full_name='Auth Candidate',
            email='authcand@queue.test',
            skills=['Python'],
            years_experience=2.0,
            education_level=EducationLevel.BACHELORS,
        )
        with patch('apps.resumes.tasks.parse_resume_pdf_bytes', return_value=parsed_ok):
            ok_res = self.client.post(reverse('resumes:retry_failed_batch', args=[batch.id]))
        self.assertEqual(ok_res.status_code, 302)
        log.refresh_from_db()
        batch.refresh_from_db()
        self.assertEqual(log.status, FileProcessingStatus.COMPLETED)
        self.assertEqual(batch.status, BatchStatus.COMPLETED)


class UserActivityMiddlewareTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='activity.user@example.test',
            password='StrongPassword2026!',
            full_name='Activity Tester',
            role=UserRole.CANDIDATE,
        )
        self.stale_time = timezone.now() - timedelta(hours=7)
        User.objects.filter(pk=self.user.pk).update(last_activity_at=self.stale_time)
        self.user.refresh_from_db()

    def test_middleware_updates_last_activity_when_request_user_is_simple_lazy_object(self):
        from django.http import HttpResponse
        from django.test import RequestFactory
        from django.utils.functional import SimpleLazyObject
        from apps.accounts.middleware import UserActivityMiddleware

        request = RequestFactory().get('/')
        request.user = SimpleLazyObject(lambda: User.objects.get(pk=self.user.pk))
        self.assertIs(type(request.user), SimpleLazyObject)

        middleware = UserActivityMiddleware(lambda req: HttpResponse('ok'))
        res = middleware(request)
        self.assertEqual(res.status_code, 200)

        self.user.refresh_from_db()
        self.assertGreater(self.user.last_activity_at, self.stale_time)

    def test_public_homepage_and_authenticated_dashboard_load_with_stale_activity(self):
        # Anonymous GET on public homepage does not error
        anon_res = self.client.get(reverse('core:landing'))
        self.assertEqual(anon_res.status_code, 200)

        # Authenticated session where AuthenticationMiddleware wraps request.user in SimpleLazyObject
        self.assertTrue(
            self.client.login(email='activity.user@example.test', password='StrongPassword2026!')
        )

        # Reset activity timestamp to >6h ago to trigger update on homepage
        User.objects.filter(pk=self.user.pk).update(last_activity_at=self.stale_time)
        home_res = self.client.get(reverse('core:landing'))
        self.assertEqual(home_res.status_code, 200)
        self.user.refresh_from_db()
        first_seen = self.user.last_activity_at
        self.assertGreater(first_seen, self.stale_time)

        # Authenticated workspace page loads cleanly and throttles recent repeat updates
        dash_res = self.client.get(reverse('core:dashboard'))
        self.assertEqual(dash_res.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.last_activity_at, first_seen)

    def test_middleware_handles_anonymous_simple_lazy_object(self):
        from django.contrib.auth.models import AnonymousUser
        from django.http import HttpResponse
        from django.test import RequestFactory
        from django.utils.functional import SimpleLazyObject
        from apps.accounts.middleware import UserActivityMiddleware

        request = RequestFactory().get('/')
        request.user = SimpleLazyObject(AnonymousUser)

        middleware = UserActivityMiddleware(lambda req: HttpResponse('anon ok'))
        res = middleware(request)
        self.assertEqual(res.status_code, 200)


class RecruiterDashboardPipelineStatsTests(TestCase):
    def setUp(self):
        self.comp_a = Company.objects.create(name='Pipeline Alpha')
        self.comp_b = Company.objects.create(name='Pipeline Beta')

        self.hr_a = User.objects.create_user(
            email='hra@pipeline.test', password='Password123!', full_name='HR Alpha', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_a, company=self.comp_a, role=MembershipRole.HR_ADMIN)

        self.hr_b = User.objects.create_user(
            email='hrb@pipeline.test', password='Password123!', full_name='HR Beta', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr_b, company=self.comp_b, role=MembershipRole.HR_ADMIN)

        self.skill_py = Skill.objects.create(name='Python', slug='python')
        self.vac_a = JobVacancy.objects.create(
            company=self.comp_a,
            created_by=self.hr_a,
            title='Backend Engineer',
            description='Python backend role',
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_a, skill=self.skill_py, is_required=True)

        self.vac_b = JobVacancy.objects.create(
            company=self.comp_b,
            created_by=self.hr_b,
            title='Beta Engineer',
            description='Beta role',
            status=VacancyStatus.PUBLISHED,
        )
        VacancySkill.objects.create(vacancy=self.vac_b, skill=self.skill_py, is_required=True)

    def test_dashboard_pipeline_stage_distribution_counts_all_four_new_applications(self):
        # Create 4 NEW applications for Company A with distinct scores/timestamps
        for idx, score in enumerate((95, 82, 68, 45), start=1):
            cand = CandidateProfile.objects.create(
                full_name=f'Alpha Candidate {idx}',
                email=f'alpha.cand{idx}@pipeline.test',
                years_experience=idx,
                education_level=EducationLevel.BACHELORS,
                consent_given=True,
            )
            Application.objects.create(
                company=self.comp_a,
                vacancy=self.vac_a,
                candidate_profile=cand,
                status=ApplicationStatus.NEW,
                compatibility_score=score,
            )

        # Create applications in Company B that must remain strictly isolated
        beta_cand_1 = CandidateProfile.objects.create(
            full_name='Beta Candidate 1', email='beta1@pipeline.test', consent_given=True
        )
        beta_cand_2 = CandidateProfile.objects.create(
            full_name='Beta Candidate 2', email='beta2@pipeline.test', consent_given=True
        )
        Application.objects.create(
            company=self.comp_b,
            vacancy=self.vac_b,
            candidate_profile=beta_cand_1,
            status=ApplicationStatus.NEW,
            compatibility_score=90,
        )
        Application.objects.create(
            company=self.comp_b,
            vacancy=self.vac_b,
            candidate_profile=beta_cand_2,
            status=ApplicationStatus.SHORTLISTED,
            compatibility_score=88,
        )

        self.client.force_login(self.hr_a)
        res = self.client.get(reverse('core:dashboard'))
        self.assertEqual(res.status_code, 200)

        self.assertEqual(res.context['stats']['applications_count'], 4)
        stages_by_key = {st['key']: st for st in res.context['pipeline_stages']}

        self.assertEqual(stages_by_key[ApplicationStatus.NEW]['count'], 4)
        self.assertEqual(stages_by_key[ApplicationStatus.NEW]['pct'], 100)
        self.assertEqual(stages_by_key[ApplicationStatus.UNDER_REVIEW]['count'], 0)
        self.assertEqual(stages_by_key[ApplicationStatus.SHORTLISTED]['count'], 0)
        self.assertEqual(stages_by_key[ApplicationStatus.REJECTED]['count'], 0)
        self.assertEqual(stages_by_key[ApplicationStatus.HIRED]['count'], 0)
        self.assertNotIn(ApplicationStatus.WITHDRAWN, stages_by_key)
        self.assertEqual(sum(st['count'] for st in res.context['pipeline_stages']), 4)

        # Cross-check against Applications Pipeline counts for consistency
        pipeline_res = self.client.get(reverse('applications:recruiter_pipeline'))
        self.assertEqual(pipeline_res.status_code, 200)
        self.assertEqual(pipeline_res.context['status_counts']['ALL'], 4)
        self.assertEqual(pipeline_res.context['status_counts'][ApplicationStatus.NEW], 4)


class Phase3CandidateWorkspaceTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Nova Systems')
        self.hr = User.objects.create_user(
            email='hr@nova.test', password='Password123!', full_name='HR Nova', role=UserRole.HR_ADMIN
        )
        Membership.objects.create(user=self.hr, company=self.company, role=MembershipRole.HR_ADMIN)

        self.cand_user = User.objects.create_user(
            email='jane.cand@nova.test', password='Password123!', full_name='Jane Candidate', role=UserRole.CANDIDATE
        )
        self.other_cand_user = User.objects.create_user(
            email='other.cand@nova.test', password='Password123!', full_name='Other Candidate', role=UserRole.CANDIDATE
        )

        self.profile = CandidateProfile.objects.create(
            user=self.cand_user,
            full_name='Jane Candidate',
            email='jane.cand@nova.test',
            headline='Backend Python Engineer',
            years_experience=4,
            education_level=EducationLevel.BACHELORS,
            consent_given=True,
        )
        self.skill_py = Skill.objects.create(name='Python', slug='python')
        self.skill_dj = Skill.objects.create(name='Django', slug='django')
        self.skill_k8s = Skill.objects.create(name='Kubernetes', slug='kubernetes')
        self.skill_sql = Skill.objects.create(name='SQL', slug='sql')

        ProfileSkill.objects.create(profile=self.profile, skill=self.skill_py, source=SkillSource.SELF_REPORTED)
        ProfileSkill.objects.create(profile=self.profile, skill=self.skill_dj, source=SkillSource.PARSED)

        self.vac_open_match = JobVacancy.objects.create(
            company=self.company,
            created_by=self.hr,
            title='Senior Python Engineer',
            department='Platform',
            location='Remote',
            employment_type=EmploymentType.FULL_TIME,
            min_experience_years=3,
            required_education_level=EducationLevel.BACHELORS,
            description='Build Python and Django APIs.',
            status=VacancyStatus.PUBLISHED,
            published_at=timezone.now(),
        )
        VacancySkill.objects.create(vacancy=self.vac_open_match, skill=self.skill_py, is_required=True)
        VacancySkill.objects.create(vacancy=self.vac_open_match, skill=self.skill_dj, is_required=True)
        VacancySkill.objects.create(vacancy=self.vac_open_match, skill=self.skill_sql, is_required=False)

        self.vac_open_gap = JobVacancy.objects.create(
            company=self.company,
            created_by=self.hr,
            title='Cloud Infrastructure Engineer',
            department='SRE',
            location='Berlin',
            employment_type=EmploymentType.CONTRACT,
            min_experience_years=6,
            required_education_level=EducationLevel.MASTERS,
            description='Operate Kubernetes clusters.',
            status=VacancyStatus.PUBLISHED,
            published_at=timezone.now(),
        )
        VacancySkill.objects.create(vacancy=self.vac_open_gap, skill=self.skill_k8s, is_required=True)

        self.vac_draft = JobVacancy.objects.create(
            company=self.company,
            created_by=self.hr,
            title='Secret Draft Role',
            description='Draft only',
            status=VacancyStatus.DRAFT,
        )
        VacancySkill.objects.create(vacancy=self.vac_draft, skill=self.skill_py, is_required=True)

        self.vac_closed_applied = JobVacancy.objects.create(
            company=self.company,
            created_by=self.hr,
            title='Closed Platform Role',
            location='Austin',
            employment_type=EmploymentType.FULL_TIME,
            min_experience_years=2,
            required_education_level=EducationLevel.BACHELORS,
            description='Closed after applications.',
            status=VacancyStatus.CLOSED,
        )
        VacancySkill.objects.create(vacancy=self.vac_closed_applied, skill=self.skill_py, is_required=True)

        self.vac_closed_unapplied = JobVacancy.objects.create(
            company=self.company,
            created_by=self.hr,
            title='Closed Unapplied Role',
            description='Unapplied closed vacancy.',
            status=VacancyStatus.CLOSED,
        )
        VacancySkill.objects.create(vacancy=self.vac_closed_unapplied, skill=self.skill_py, is_required=True)

        self.pool_entry = TalentPoolEntry.objects.create(
            company=self.company,
            candidate_profile=self.profile,
            internal_notes='TOP_SECRET_RECRUITER_NOTE_DO_NOT_LEAK',
            recruiter_rating=5,
            verified_years_experience=5,
        )
        self.app_closed = Application.objects.create(
            company=self.company,
            vacancy=self.vac_closed_applied,
            candidate_profile=self.profile,
            talent_pool_entry=self.pool_entry,
            status=ApplicationStatus.SHORTLISTED,
            compatibility_score=85,
            matched_skills_json=['Python'],
            missing_skills_json=[],
            score_breakdown_json={'explanation': 'Strong Python match.'},
        )

    def test_candidate_dashboard_renders_personalized_overview_without_recruiter_data(self):
        self.client.force_login(self.cand_user)
        res = self.client.get(reverse('core:dashboard'))
        self.assertEqual(res.status_code, 200)
        self.assertIn('profile_checklist', res.context)
        self.assertIn('app_stats', res.context)
        self.assertIn('top_skill_gaps', res.context)
        self.assertEqual(res.context['app_stats']['total'], 1)
        self.assertEqual(res.context['app_stats']['shortlisted'], 1)

        html = res.content.decode('utf-8')
        self.assertIn('Senior Python Engineer', html)
        self.assertIn('Kubernetes', html)
        self.assertNotIn('TOP_SECRET_RECRUITER_NOTE_DO_NOT_LEAK', html)

    def test_job_discovery_filters_sort_and_excludes_non_published_roles(self):
        self.client.force_login(self.cand_user)
        res = self.client.get(
            reverse('vacancies:list'),
            {
                'q': 'Python',
                'employment_type': EmploymentType.FULL_TIME,
                'location': 'Remote',
                'experience': '4',
                'education': str(EducationLevel.BACHELORS),
                'sort': 'match',
            },
        )
        self.assertEqual(res.status_code, 200)
        titles = [item['vacancy'].title for item in res.context['vacancy_items']]
        self.assertEqual(titles, ['Senior Python Engineer'])
        self.assertNotIn('Secret Draft Role', titles)
        self.assertNotIn('Closed Platform Role', titles)

        # Skill filter picks up Cloud Infrastructure Engineer
        res_skill = self.client.get(reverse('vacancies:list'), {'skill': 'Kubernetes'})
        self.assertEqual(res_skill.status_code, 200)
        titles_skill = [item['vacancy'].title for item in res_skill.context['vacancy_items']]
        self.assertEqual(titles_skill, ['Cloud Infrastructure Engineer'])

    def test_vacancy_detail_allows_applied_closed_role_and_blocks_unapplied_closed_or_draft(self):
        self.client.force_login(self.cand_user)

        open_res = self.client.get(reverse('vacancies:detail', args=[self.vac_open_match.pk]))
        self.assertEqual(open_res.status_code, 200)
        self.assertIn('criterion_rows', open_res.context)
        self.assertFalse(open_res.context['is_closed'])

        applied_closed_res = self.client.get(reverse('vacancies:detail', args=[self.vac_closed_applied.pk]))
        self.assertEqual(applied_closed_res.status_code, 200)
        self.assertTrue(applied_closed_res.context['is_closed'])
        self.assertIn('Applications Closed', applied_closed_res.content.decode('utf-8'))

        unapplied_closed_res = self.client.get(reverse('vacancies:detail', args=[self.vac_closed_unapplied.pk]))
        self.assertEqual(unapplied_closed_res.status_code, 404)

        draft_res = self.client.get(reverse('vacancies:detail', args=[self.vac_draft.pk]))
        self.assertEqual(draft_res.status_code, 404)

    def test_candidate_applications_filtering_withdraw_and_privacy(self):
        self.client.force_login(self.cand_user)

        res = self.client.get(reverse('applications:candidate_list'), {'status': ApplicationStatus.SHORTLISTED})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.context['applications']), 1)
        html = res.content.decode('utf-8')
        self.assertIn('Closed Platform Role', html)
        self.assertNotIn('TOP_SECRET_RECRUITER_NOTE_DO_NOT_LEAK', html)

        # Recruiter pipeline stays blocked for candidates
        pipeline_res = self.client.get(reverse('applications:recruiter_pipeline'))
        self.assertEqual(pipeline_res.status_code, 403)

        # Candidate can withdraw own application
        withdraw_res = self.client.post(reverse('applications:withdraw', args=[self.app_closed.pk]))
        self.assertEqual(withdraw_res.status_code, 302)
        self.app_closed.refresh_from_db()
        self.assertEqual(self.app_closed.status, ApplicationStatus.WITHDRAWN)

    def test_resume_manager_validation_parsing_and_recruiter_preservation(self):
        self.client.force_login(self.cand_user)

        get_res = self.client.get(reverse('candidates:resume_manage'))
        self.assertEqual(get_res.status_code, 200)

        # Reject non-PDF extension
        bad_file = SimpleUploadedFile('resume.txt', b'plain text', content_type='text/plain')
        bad_res = self.client.post(reverse('candidates:resume_manage'), {'resume_file': bad_file})
        self.assertEqual(bad_res.status_code, 302)
        self.profile.refresh_from_db()
        self.assertFalse(bool(self.profile.resume_file))

        # Valid PDF parses and preserves recruiter-verified attributes & pipeline status
        fake_parsed = ParsedResumeData(
            full_name='Jane Candidate',
            email='jane.cand@nova.test',
            phone='+1-555-0199',
            skills=['Python', 'Kubernetes'],
            years_experience=4.0,
            education_level=EducationLevel.BACHELORS,
            raw_text_length=48,
            page_count=1,
            needs_manual_review=False,
            review_flags=[],
        )
        valid_pdf = SimpleUploadedFile('jane_cv.pdf', b'%PDF-1.4\n%Valid resume bytes', content_type='application/pdf')
        with patch('apps.candidates.views.parse_resume_pdf_bytes', return_value=fake_parsed):
            ok_res = self.client.post(reverse('candidates:resume_manage'), {'resume_file': valid_pdf})
        self.assertEqual(ok_res.status_code, 302)

        self.profile.refresh_from_db()
        self.assertTrue(bool(self.profile.resume_file))
        self.assertIn('Kubernetes', self.profile.skill_names)

        self.pool_entry.refresh_from_db()
        self.assertEqual(self.pool_entry.internal_notes, 'TOP_SECRET_RECRUITER_NOTE_DO_NOT_LEAK')
        self.assertEqual(self.pool_entry.verified_years_experience, 5)

        self.app_closed.refresh_from_db()
        self.assertEqual(self.app_closed.status, ApplicationStatus.SHORTLISTED)

        # Other candidate cannot download Jane's resume
        self.client.force_login(self.other_cand_user)
        dl_denied = self.client.get(reverse('candidates:download_resume', args=[self.profile.pk]))
        self.assertEqual(dl_denied.status_code, 403)

    def test_skill_insights_deterministic_gaps_and_role_access(self):
        # Recruiter cannot access candidate skill insights
        self.client.force_login(self.hr)
        hr_res = self.client.get(reverse('candidates:skill_insights'))
        self.assertEqual(hr_res.status_code, 403)

        self.client.force_login(self.cand_user)
        res = self.client.get(reverse('candidates:skill_insights'))
        self.assertEqual(res.status_code, 200)
        missing_names = [item['name'] for item in res.context['missing_required_ranked']]
        matched_names = [item['name'] for item in res.context['matched_required_ranked']]
        self.assertIn('Kubernetes', missing_names)
        self.assertIn('Python', matched_names)
        html = res.content.decode('utf-8')
        self.assertNotIn('TOP_SECRET_RECRUITER_NOTE_DO_NOT_LEAK', html)


class LandingHeroMascotTests(TestCase):
    def test_landing_renders_updated_hero_copy_ctas_and_layered_mascot(self):
        res = self.client.get(reverse('core:landing'))
        self.assertEqual(res.status_code, 200)
        html = res.content.decode('utf-8')

        self.assertIn('FIND. MATCH. GROW.', html)
        self.assertIn('Find talent by skills, not just keywords.', html)
        self.assertIn('Discover relevant candidates. Understand their skills. Make more informed hiring decisions.', html)

        self.assertIn(reverse('accounts:register_recruiter'), html)
        self.assertIn(reverse('accounts:register_candidate'), html)
        self.assertIn(reverse('vacancies:list'), html)

        self.assertIn('id="sm-hero-mascot"', html)
        self.assertIn('id="sm-eye-left-pupil"', html)
        self.assertIn('id="sm-eye-right-pupil"', html)
        self.assertIn('id="sm-clip-eye-l"', html)
        self.assertIn('id="sm-clip-eye-r"', html)
        self.assertNotIn('sm-teal-disc-grad', html)
        self.assertNotIn('sm-teal-glow', html)
        self.assertIn('/static/js/hero-mascot.js', html)

    def test_mascot_not_included_on_authenticated_dashboard_or_settings(self):
        user = User.objects.create_user(
            email='dash.check@nova.test', password='Password123!', full_name='Dash Check', role=UserRole.CANDIDATE
        )
        self.client.force_login(user)
        for url_name in ('core:dashboard', 'core:settings'):
            res = self.client.get(reverse(url_name))
            self.assertEqual(res.status_code, 200)
            html = res.content.decode('utf-8')
            self.assertNotIn('sm-hero-mascot', html)
            self.assertNotIn('hero-mascot.js', html)


