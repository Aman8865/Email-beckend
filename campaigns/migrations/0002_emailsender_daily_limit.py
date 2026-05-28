from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('campaigns', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='emailsender',
            name='daily_limit',
            field=models.PositiveIntegerField(default=295),
        ),
    ]
