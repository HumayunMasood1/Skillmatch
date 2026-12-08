from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('candidates', '0001_initial'),
        ('companies', '0001_initial'),
        ('vacancies', '0001_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='Application',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('status', models.CharField(choices=[('NEW', 'New'), ('UNDER_REVIEW', 'Under Review'), ('SHORTLISTED', 'Shortlisted'), ('REJECTED', 'Rejected'), ('HIRED', 'Hired'), ('WITHDRAWN', 'Withdrawn')], db_index=True, default='NEW', max_length=20)),
                ('compatibility_score', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ('score_breakdown_json', models.JSONField(blank=True, default=dict)),
                ('matched_skills_json', models.JSONField(blank=True, default=list)),
                ('missing_skills_json', models.JSONField(blank=True, default=list)),
                ('needs_manual_review', models.BooleanField(db_index=True, default=False)),
                ('applied_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('candidate_profile', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='applications', to='candidates.candidateprofile')),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='applications', to='companies.company')),
                ('talent_pool_entry', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='applications', to='candidates.talentpoolentry')),
                ('vacancy', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='applications', to='vacancies.jobvacancy')),
            ],
            options={
                'db_table': 'sm_applications',
                'ordering': ['-compatibility_score', '-applied_at'],
                'indexes': [
                    models.Index(fields=['company', 'status'], name='sm_app_comp_stat_idx'),
                    models.Index(fields=['vacancy', '-compatibility_score'], name='sm_app_vac_score_idx'),
                ],
            },
        ),
        migrations.AddConstraint(
            model_name='application',
            constraint=models.UniqueConstraint(fields=('vacancy', 'candidate_profile'), name='uniq_vacancy_candidate_application'),
        ),
    ]
