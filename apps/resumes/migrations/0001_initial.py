import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('candidates', '0001_initial'),
        ('companies', '0001_initial'),
        ('vacancies', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='UploadBatch',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('attestation_accepted', models.BooleanField(default=False)),
                ('attestation_text', models.CharField(default='I confirm our organization has lawful consent or legitimate basis to process these candidate resumes.', max_length=320)),
                ('total_files', models.PositiveIntegerField(default=0)),
                ('processed_files', models.PositiveIntegerField(default=0)),
                ('successful_files', models.PositiveIntegerField(default=0)),
                ('failed_files', models.PositiveIntegerField(default=0)),
                ('manual_review_files', models.PositiveIntegerField(default=0)),
                ('total_size_bytes', models.BigIntegerField(default=0)),
                ('status', models.CharField(choices=[('PENDING', 'Pending'), ('PROCESSING', 'Processing'), ('COMPLETED', 'Completed'), ('PARTIAL', 'Completed with Errors'), ('FAILED', 'Failed')], db_index=True, default='PENDING', max_length=24)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('completed_at', models.DateTimeField(blank=True, null=True)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='upload_batches', to='companies.company')),
                ('uploaded_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='upload_batches', to=settings.AUTH_USER_MODEL)),
                ('vacancy', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='upload_batches', to='vacancies.jobvacancy')),
            ],
            options={
                'db_table': 'sm_upload_batches',
                'ordering': ['-created_at'],
                'indexes': [
                    models.Index(fields=['company', 'status'], name='sm_batch_comp_stat_idx'),
                    models.Index(fields=['company', '-created_at'], name='sm_batch_comp_dt_idx'),
                ],
            },
        ),
        migrations.CreateModel(
            name='ResumeProcessingLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('original_filename', models.CharField(max_length=255)),
                ('file_size_bytes', models.BigIntegerField(default=0)),
                ('sha256_hash', models.CharField(blank=True, db_index=True, default='', max_length=64)),
                ('stored_file', models.FileField(blank=True, null=True, upload_to='resumes/batches/%Y/%m/')),
                ('status', models.CharField(choices=[('PENDING', 'Pending'), ('PROCESSING', 'Processing'), ('COMPLETED', 'Completed'), ('FAILED', 'Failed'), ('MANUAL_REVIEW_REQUIRED', 'Manual Review Required')], db_index=True, default='PENDING', max_length=30)),
                ('error_code', models.CharField(blank=True, default='', max_length=60)),
                ('error_message', models.TextField(blank=True, default='')),
                ('extracted_summary_json', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('processed_at', models.DateTimeField(blank=True, null=True)),
                ('batch', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='logs', to='resumes.uploadbatch')),
                ('candidate_profile', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='processing_logs', to='candidates.candidateprofile')),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='resume_logs', to='companies.company')),
                ('talent_pool_entry', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='processing_logs', to='candidates.talentpoolentry')),
            ],
            options={
                'db_table': 'sm_resume_processing_logs',
                'ordering': ['id'],
                'indexes': [
                    models.Index(fields=['batch', 'status'], name='sm_rlog_batch_stat_idx'),
                    models.Index(fields=['company', 'sha256_hash'], name='sm_rlog_comp_hash_idx'),
                ],
            },
        ),
    ]
