from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('audit', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='auditlog',
            name='action',
            field=models.CharField(
                choices=[
                    ('PROFILE_VIEWED', 'Candidate Profile Accessed'),
                    ('RESUME_DOWNLOADED', 'Resume Downloaded'),
                    ('CANDIDATE_SHORTLISTED', 'Candidate Shortlisted'),
                    ('APPLICATION_STATUS_CHANGED', 'Application Status Changed'),
                    ('CONSENT_UPDATED', 'Candidate Consent Updated'),
                    ('DELETION_REQUESTED', 'Data Deletion Requested'),
                    ('BULK_UPLOAD_STARTED', 'Bulk Upload Initiated'),
                    ('VACANCY_PUBLISHED', 'Vacancy Published'),
                    ('PROFILE_LINKED', 'Candidate Profile Verified & Linked'),
                    ('RETENTION_PURGE', '12-Month Retention Policy Executed'),
                    ('CANDIDATE_ASSIGNED', 'Candidate Assigned to Vacancy'),
                ],
                db_index=True,
                max_length=40,
            ),
        ),
    ]
