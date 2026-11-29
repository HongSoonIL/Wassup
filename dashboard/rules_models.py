from django.db import models


TONE_GUIDANCE_LIMIT = 1200


class DialogueRules(models.Model):
    SINGLETON_PK = 1

    id = models.PositiveSmallIntegerField(primary_key=True, default=SINGLETON_PK, editable=False)
    revision = models.PositiveBigIntegerField(default=0)
    tone_guidance = models.TextField(max_length=TONE_GUIDANCE_LIMIT, blank=True)

    class Meta:
        verbose_name = '대화 규칙'
        default_permissions = ('change',)
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name='dashboard_dialogue_rules_singleton'),
        ]

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=cls.SINGLETON_PK).first() or cls()

    @classmethod
    def current_tone_guidance(cls):
        return cls.objects.filter(pk=cls.SINGLETON_PK).values_list('tone_guidance', flat=True).first() or ''
