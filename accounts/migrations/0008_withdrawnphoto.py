from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0007_signupinvite_alter_personalpost_photo')]

    operations = [
        migrations.CreateModel(
            name='WithdrawnPhoto',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=100, unique=True)),
            ],
        ),
    ]
