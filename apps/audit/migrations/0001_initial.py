from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('companies', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='AuditLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(choices=[('PROFILE_VIEWED', 'Candidate Profile Accessed'), ('RESUME_DOWNLOADED', 'Resume Downloaded'), ('CANDIDATE_SHORTLISTED', 'Candidate Shortlisted'), ('APPLICATION_STATUS_CHANGED', 'Application Status Changed'), ('CONSENT_UPDATED', 'Candidate Consent Updated'), ('DELETION_REQUESTED', 'Data Deletion Requested'), ('BULK_UPLOAD_STARTED', 'Bulk Upload Initiated'), ('VACANCY_PUBLISHED', 'Vacancy Published'), ('PROFILE_LINKED', 'Candidate Profile Verified & Linked'), ('RETENTION_PURGE', '12-Month Retention Policy Executed')], db_index=True, max_length=40)),
                ('target_type', models.CharField(max_length=64)),
                ('target_id', models.CharField(max_length=64)),
                ('metadata_json', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_events', to=settings.AUTH_USER_MODEL)),
                ('company', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='audit_logs', to='companies.company')),
            ],
            options={
                'db_table': 'sm_audit_logs',
                'ordering': ['-created_at'],
                'indexes': [
                    models.Index(fields=['company', 'action', '-created_at'], name='sm_aud_comp_act_idx'),
                    models.Index(fields=['actor', '-created_at'], name='sm_aud_actor_dt_idx'),
                ],
            },
        ),
    ]
