from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('app01', '0029_submissionjob_outboxevent'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='problems',
            index=models.Index(fields=['difficulty', 'category'], name='problem_diff_cat_idx'),
        ),
        migrations.AddConstraint(
            model_name='problems',
            constraint=models.UniqueConstraint(fields=('category', 'id'), name='uniq_problem_cat_extid'),
        ),
        migrations.AddIndex(
            model_name='problemrecords',
            index=models.Index(fields=['user', 'create_date'], name='problem_user_hist_idx'),
        ),
        migrations.AddIndex(
            model_name='problemrecords',
            index=models.Index(fields=['user', 'problem', 'test', 'create_date'], name='problem_user_test_idx'),
        ),
        migrations.AddIndex(
            model_name='problems2concepts',
            index=models.Index(fields=['concept', 'problem'], name='p2c_concept_problem_idx'),
        ),
        migrations.AddIndex(
            model_name='users2concepts',
            index=models.Index(fields=['user', 'add_date', 'concept'], name='u2c_user_date_idx'),
        ),
        migrations.AddIndex(
            model_name='testrecord',
            index=models.Index(fields=['user', 'test_date', 'category'], name='test_user_date_idx'),
        ),
        migrations.AddIndex(
            model_name='problemsrecommendation',
            index=models.Index(fields=['user', 'category'], name='reco_user_category_idx'),
        ),
        migrations.AddConstraint(
            model_name='problemsrecommendation',
            constraint=models.UniqueConstraint(fields=('user', 'problem', 'category'), name='uniq_reco_user_prob_cat'),
        ),
        migrations.AddIndex(
            model_name='problemstest',
            index=models.Index(fields=['testCategory', 'user', 'simulationNum'], name='ptest_kind_user_idx'),
        ),
    ]
