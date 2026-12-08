from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('companies', '0001_initial'),
        ('vacancies', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='CandidateProfile',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('full_name', models.CharField(blank=True, default='', max_length=180)),
                ('email', models.EmailField(blank=True, db_index=True, max_length=255, null=True, unique=True)),
                ('phone', models.CharField(blank=True, default='', max_length=40)),
                ('headline', models.CharField(blank=True, default='', max_length=200)),
                ('years_experience', models.DecimalField(blank=True, decimal_places=1, max_digits=4, null=True)),
                ('education_level', models.IntegerField(blank=True, choices=[(0, 'Not Required'), (1, 'High School / Diploma'), (2, 'Associate Degree'), (3, "Bachelor's Degree"), (4, "Master's Degree"), (5, 'Doctorate / PhD')], null=True)),
                ('education_summary', models.TextField(blank=True, default='')),
                ('experience_summary', models.TextField(blank=True, default='')),
                ('projects_summary', models.TextField(blank=True, default='')),
                ('resume_file', models.FileField(blank=True, null=True, upload_to='resumes/profiles/%Y/%m/')),
                ('resume_sha256', models.CharField(blank=True, db_index=True, default='', max_length=64)),
                ('parsed_data_json', models.JSONField(blank=True, default=dict)),
                ('needs_manual_review', models.BooleanField(db_index=True, default=False)),
                ('review_flags', models.JSONField(blank=True, default=list)),
                ('consent_given', models.BooleanField(default=False)),
                ('consent_updated_at', models.DateTimeField(blank=True, null=True)),
                ('last_activity_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ('is_anonymized', models.BooleanField(default=False)),
                ('link_verification_code', models.CharField(blank=True, default='', max_length=12)),
                ('link_verification_expires_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('user', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='candidate_profile', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'sm_candidate_profiles',
                'indexes': [models.Index(fields=['last_activity_at', 'is_anonymized'], name='sm_cand_act_anon_idx')],
            },
        ),
        migrations.CreateModel(
            name='TalentPoolEntry',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('source', models.CharField(choices=[('BULK_UPLOAD', 'Bulk Resume Upload'), ('DIRECT_APPLICATION', 'Direct Application'), ('MANUAL', 'Manual Entry')], default='BULK_UPLOAD', max_length=24)),
                ('internal_notes', models.TextField(blank=True, default='')),
                ('recruiter_rating', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('needs_manual_review', models.BooleanField(default=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('added_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='added_pool_entries', to=settings.AUTH_USER_MODEL)),
                ('candidate_profile', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='talent_pool_entries', to='candidates.candidateprofile')),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='talent_pool_entries', to='companies.company')),
            ],
            options={
                'db_table': 'sm_talent_pool_entries',
                'indexes': [models.Index(fields=['company', 'needs_manual_review'], name='sm_pool_comp_rev_idx')],
            },
        ),
        migrations.CreateModel(
            name='ProfileSkill',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('source', models.CharField(choices=[('PARSED', 'Resume Parsed'), ('SELF_REPORTED', 'Candidate Self-Reported'), ('RECRUITER_VERIFIED', 'Recruiter Verified')], default='PARSED', max_length=24)),
                ('verified', models.BooleanField(default=False)),
                ('profile', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='profile_skills', to='candidates.candidateprofile')),
                ('skill', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='candidate_profile_links', to='vacancies.skill')),
            ],
            options={
                'db_table': 'sm_profile_skills',
            },
        ),
        migrations.CreateModel(
            name='PoolEntrySkill',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('source', models.CharField(choices=[('PARSED', 'Resume Parsed'), ('SELF_REPORTED', 'Candidate Self-Reported'), ('RECRUITER_VERIFIED', 'Recruiter Verified')], default='PARSED', max_length=24)),
                ('pool_entry', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='pool_skills', to='candidates.talentpoolentry')),
                ('skill', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='pool_entry_links', to='vacancies.skill')),
            ],
            options={
                'db_table': 'sm_pool_entry_skills',
            },
        ),
        migrations.AddConstraint(
            model_name='talentpoolentry',
            constraint=models.UniqueConstraint(fields=('company', 'candidate_profile'), name='uniq_company_candidate_pool'),
        ),
        migrations.AddConstraint(
            model_name='profileskill',
            constraint=models.UniqueConstraint(fields=('profile', 'skill'), name='uniq_profile_skill'),
        ),
        migrations.AddConstraint(
            model_name='poolentryskill',
            constraint=models.UniqueConstraint(fields=('pool_entry', 'skill'), name='uniq_pool_entry_skill'),
        ),
    ]
