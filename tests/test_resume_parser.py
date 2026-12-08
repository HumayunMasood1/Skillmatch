from types import SimpleNamespace
import unittest

from apps.resumes.parser import (
    EmptyPDFError,
    extract_text_from_pdf_bytes,
    parse_resume_text,
)
from apps.resumes.validators import (
    MAX_BATCH_BYTES,
    MAX_FILE_BYTES,
    MAX_FILES_PER_BATCH,
    is_pdf_magic_header,
    validate_bulk_upload_request,
)


class ResumeParserAndValidatorTests(unittest.TestCase):
    def test_parse_resume_text_extracts_structured_fields_without_invention(self):
        sample = """
        Tariq Mahmood
        tariq.mahmood@example.com | +44 7700 900412

        Experience
        Backend Engineer (2020 - 2025)
        Built multi-tenant Django and MySQL services with Celery, Redis, and Docker.

        Education
        B.Sc. in Computer Science

        Skills
        Python, Django, MySQL, Redis, Celery, Docker, REST API

        Projects
        SkillMatch ATS Engine — implemented weighted scoring and PDF parsing.
        """
        parsed = parse_resume_text(sample)
        self.assertEqual(parsed.full_name, 'Tariq Mahmood')
        self.assertEqual(parsed.email, 'tariq.mahmood@example.com')
        self.assertIn('+44 7700 900412', parsed.phone)
        self.assertEqual(parsed.education_level, 3)
        self.assertEqual(parsed.years_experience, 5.0)
        self.assertIn('Python', parsed.skills)
        self.assertIn('Django', parsed.skills)
        self.assertIn('MySQL', parsed.skills)
        self.assertIn('SkillMatch ATS Engine', parsed.projects_summary)
        self.assertFalse(parsed.needs_manual_review)

    def test_missing_fields_flag_manual_review_never_invented(self):
        minimal = "Experienced professional seeking new opportunities in operations."
        parsed = parse_resume_text(minimal)
        self.assertEqual(parsed.email, '')
        self.assertIsNone(parsed.years_experience)
        self.assertIsNone(parsed.education_level)
        self.assertTrue(parsed.needs_manual_review)
        self.assertIn('missing_email', parsed.review_flags)

    def test_empty_pdf_raises_empty_pdf_error(self):
        with self.assertRaises(EmptyPDFError):
            extract_text_from_pdf_bytes(b'')

    def test_pdf_magic_header_check(self):
        self.assertTrue(is_pdf_magic_header(b'%PDF-1.7 ...'))
        self.assertFalse(is_pdf_magic_header(b'Not a PDF'))

    def test_bulk_upload_limits_and_attestation(self):
        ok_file = SimpleNamespace(name='cv.pdf', size=1024)
        res_no_att = validate_bulk_upload_request([ok_file], attestation_accepted=False)
        self.assertFalse(res_no_att.is_valid)

        too_many = [SimpleNamespace(name=f'cv_{i}.pdf', size=1024) for i in range(MAX_FILES_PER_BATCH + 1)]
        res_many = validate_bulk_upload_request(too_many, attestation_accepted=True)
        self.assertFalse(res_many.is_valid)

        oversized = [SimpleNamespace(name='huge.pdf', size=MAX_FILE_BYTES + 1)]
        res_big = validate_bulk_upload_request(oversized, attestation_accepted=True)
        self.assertFalse(res_big.is_valid)

        valid = validate_bulk_upload_request([ok_file], attestation_accepted=True)
        self.assertTrue(valid.is_valid)

        # Combined batch limit check (> 100 MB across 25 valid 4.5 MB files)
        batch_big = [SimpleNamespace(name=f'b_{i}.pdf', size=4_500_000) for i in range(25)]
        self.assertGreater(sum(f.size for f in batch_big), MAX_BATCH_BYTES)
        res_batch = validate_bulk_upload_request(batch_big, attestation_accepted=True)
        self.assertFalse(res_batch.is_valid)

        non_pdf = [SimpleNamespace(name='resume.docx', size=1024)]
        res_ext = validate_bulk_upload_request(non_pdf, attestation_accepted=True)
        self.assertFalse(res_ext.is_valid)

    def test_overlapping_experience_intervals_merged_and_extra_skills_matched(self):
        sample = """
        Amina Farooq
        amina.farooq@example.com

        Experience
        Software Engineer (2020 - 2024)
        Part-time Mentor (2021 - 2023)

        Education
        M.Sc. Data Engineering

        Skills
        Python, Airflow
        """
        parsed = parse_resume_text(sample, extra_skill_names=['Airflow'])
        self.assertEqual(parsed.years_experience, 4.0)
        self.assertEqual(parsed.education_level, 4)
        self.assertIn('Python', parsed.skills)
        self.assertIn('Airflow', parsed.skills)
        self.assertFalse(parsed.needs_manual_review)


if __name__ == '__main__':
    unittest.main()
