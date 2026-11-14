import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('app01', '0028_problems_equation_problems_segmented_text'),
    ]

    operations = [
        migrations.CreateModel(
            name='OutboxEvent',
            fields=[
                ('event_id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('topic', models.CharField(max_length=128)),
                ('event_type', models.CharField(max_length=128)),
                ('aggregate_type', models.CharField(max_length=64)),
                ('aggregate_id', models.CharField(max_length=128)),
                ('event_key', models.CharField(max_length=128)),
                ('payload', models.JSONField(default=dict)),
                ('status', models.CharField(choices=[('pending', '待发布'), ('processing', '发布中'), ('published', '已发布')], default='pending', max_length=16)),
                ('attempts', models.PositiveIntegerField(default=0)),
                ('last_error', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('published_at', models.DateTimeField(blank=True, null=True)),
            ],
        ),
        migrations.CreateModel(
            name='SubmissionJob',
            fields=[
                ('nid', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('idempotency_key', models.CharField(max_length=128)),
                ('status', models.CharField(choices=[('queued', '排队中'), ('running', '处理中'), ('succeeded', '已完成'), ('failed', '失败')], default='queued', max_length=16)),
                ('message', models.CharField(blank=True, default='', max_length=255)),
                ('result', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('started_at', models.DateTimeField(blank=True, null=True)),
                ('finished_at', models.DateTimeField(blank=True, null=True)),
                ('test', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='analysis_jobs', to='app01.testrecord')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='submission_jobs', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.AddIndex(
            model_name='outboxevent',
            index=models.Index(fields=['status', 'created_at'], name='outbox_status_idx'),
        ),
        migrations.AddIndex(
            model_name='submissionjob',
            index=models.Index(fields=['status', 'created_at'], name='submission_status_idx'),
        ),
        migrations.AddIndex(
            model_name='submissionjob',
            index=models.Index(fields=['user', 'status'], name='submission_user_idx'),
        ),
        migrations.AddConstraint(
            model_name='submissionjob',
            constraint=models.UniqueConstraint(fields=('user', 'idempotency_key'), name='uniq_submission_job_key'),
        ),
    ]
