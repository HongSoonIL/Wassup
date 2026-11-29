from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0008_withdrawnphoto')]

    operations = [
        migrations.AddField(
            model_name='user',
            name='recovery_code_digest',
            field=models.CharField(max_length=64, blank=True, default='', db_default='', editable=False),
        ),
    ]
