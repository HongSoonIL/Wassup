import django.db.models.deletion
import world.clock
from django.conf import settings
from django.db import migrations, models


def record_baselines(apps, schema_editor):
    database = schema_editor.connection.alias
    Character = apps.get_model("world", "Character")
    Photo = apps.get_model("world", "ProfilePhoto")
    for pk, name, image in Character.objects.using(database).values_list("pk", "name", "profile_image"):
        bundled = name if not image and name in ("도현", "서윤") else ""
        if image or bundled:
            photos = Photo.objects.using(database).filter(character_id=pk)
            if not photos.filter(image=image or "", bundled_portrait=bundled).exists():
                photos.create(character_id=pk, image=image or "", bundled_portrait=bundled, set_at=None)


def remove_unsupported_photos(apps, schema_editor):
    # Django 0007 requires an uploaded file and a date on each history entry.
    photos = apps.get_model("world", "ProfilePhoto").objects.using(schema_editor.connection.alias)
    photos.filter(models.Q(set_at__isnull=True) | ~models.Q(bundled_portrait="")).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("world", "0007_profile_photo_history"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="profilephoto",
            name="bundled_portrait",
            field=models.CharField(blank=True, max_length=20, verbose_name="기본 프사"),
        ),
        migrations.AlterField(
            model_name="profilephoto",
            name="image",
            field=models.ImageField(blank=True, upload_to="characters/profile/", verbose_name="프사"),
        ),
        migrations.AlterField(
            model_name="profilephoto",
            name="set_at",
            field=models.DateTimeField(blank=True, default=world.clock.world_now, null=True, verbose_name="프사로 바꾼 시각"),
        ),
        migrations.AlterModelOptions(
            name="profilephoto",
            options={
                "ordering": [models.F("set_at").desc(nulls_last=True), "-id"],
                "verbose_name": "프사 이력",
                "verbose_name_plural": "프사 이력",
            },
        ),
        migrations.AddConstraint(
            model_name="profilephoto",
            constraint=models.CheckConstraint(
                condition=models.Q(image="") ^ models.Q(bundled_portrait=""),
                name="portrait_one_source",
            ),
        ),
        migrations.CreateModel(
            name="FeedLike",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "post",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="world.feedpost"
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "post"), name="feed_like_unique_user_post"
                    )
                ],
            },
        ),
        migrations.RunPython(record_baselines, remove_unsupported_photos),
    ]
