from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('candidates', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='talentpoolentry',
            name='review_verified',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='talentpoolentry',
            name='skills_verified',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='talentpoolentry',
            name='verified_education_level',
            field=models.IntegerField(
                blank=True,
                choices=[
                    (0, 'Not Required'),
                    (1, 'High School / Diploma'),
                    (2, 'Associate Degree'),
                    (3, "Bachelor's Degree"),
                    (4, "Master's Degree"),
                    (5, 'Doctorate / PhD'),
                ],
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='talentpoolentry',
            name='verified_years_experience',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=4, null=True),
        ),
    ]
