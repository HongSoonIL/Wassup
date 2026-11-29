from django.db import models
from django.utils import timezone


class ProviderCall(models.Model):
    class Purpose(models.TextChoices):
        CHAT = 'chat', '일반 대화'
        PROACTIVE = 'proactive', '선제 메시지'
        MEMORY = 'memory', '기억 추출'
        WEEKLY = 'weekly', '주간 계획'
        DAY_DRAFT = 'day_draft', '일과·일기 제안'
        USER_PHOTO = 'user_photo', '사용자 사진 해석'
        IMAGE = 'image', '이미지 생성'

    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    purpose = models.CharField(max_length=16, choices=Purpose.choices)
    model = models.CharField(max_length=120)
    failed = models.BooleanField()
    elapsed_ms = models.PositiveBigIntegerField()
    input_tokens = models.PositiveBigIntegerField(null=True)
    output_tokens = models.PositiveBigIntegerField(null=True)
    total_tokens = models.PositiveBigIntegerField(null=True)
    cost_usd = models.DecimalField(max_digits=24, decimal_places=12, null=True)
