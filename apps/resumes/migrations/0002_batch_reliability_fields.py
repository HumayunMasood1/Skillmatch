from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('resumes', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='uploadbatch',
            name='dispatch_error',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='resumeprocessinglog',
            name='processing_started_at',
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name='resumeprocessinglog',
            name='retry_count',
            field=models.PositiveSmallIntegerField(default=0),
        ),
    ]
