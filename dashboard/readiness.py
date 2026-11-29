from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Count, DateField, Exists, ExpressionWrapper, F, OuterRef, Q
from django.db.models.functions import TruncDate
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from chat.models import Message, ReplyBubble, ReplyPlan
from world.clock import world_now
from world.models import FeedPost, PublicationWeek
from world.publication_models import PhotoJob

from .admin import character_admin_links
from .views import operator


# Allow a normal worker poll and the bounded preference-change retry.
LATE_AFTER = timedelta(minutes=1)
KST = ZoneInfo('Asia/Seoul')


def chat_participation(today, days):
    # A signup on the cutoff date still has part of its target day ahead.
    cutoff = datetime.combine(today - timedelta(days=days), time.min, tzinfo=KST)
    cohort = get_user_model().objects.filter(agreed_at__lt=cutoff)
    target_day = ExpressionWrapper(TruncDate('room__user__agreed_at', tzinfo=KST) + days, output_field=DateField())
    messages = Message.objects.filter(room__user_id=OuterRef('pk'), sender=Message.Sender.USER).annotate(
        chat_day=TruncDate('created_at', tzinfo=KST),
    ).filter(chat_day=target_day)
    counts = cohort.aggregate(signups=Count('pk'), chatted=Count('pk', filter=Exists(messages)))
    percent = 100 * counts['chatted'] / counts['signups'] if counts['signups'] else None
    return {'days': days, **counts, 'percent': percent}


def readiness_totals(now):
    day_start = now - timedelta(days=1)
    late_before = now - LATE_AFTER
    awaiting_first = (
        ReplyPlan.Status.PLANNED, ReplyPlan.Status.GENERATING, ReplyPlan.Status.READ, ReplyPlan.Status.READY,
    )
    overdue_reply = Q(status__in=awaiting_first, reply_at__lt=late_before)
    failed_reply = Q(status=ReplyPlan.Status.FAILED)
    replies = ReplyPlan.objects.filter(overdue_reply | failed_reply).aggregate(
        overdue=Count('pk', filter=overdue_reply), failed=Count('pk', filter=failed_reply),
    )
    publications = FeedPost.objects.filter(state__in=(FeedPost.State.SCHEDULED, FeedPost.State.FAILED)).aggregate(
        overdue=Count('pk', filter=Q(state=FeedPost.State.SCHEDULED, publish_at__lt=late_before)),
        failed=Count('pk', filter=Q(state=FeedPost.State.FAILED)),
    )

    # Position zero is the first actual delivery, even when a later bubble is cancelled.
    delivered = ReplyBubble.objects.filter(
        position=0, status=ReplyBubble.Status.SENT, message__created_at__range=(day_start, now),
    ).aggregate(
        total=Count('pk'),
        late=Count('pk', filter=Q(message__created_at__gt=F('plan__reply_at') + LATE_AFTER)),
        fallback=Count('pk', filter=Q(plan__model_name='fallback')),
    )

    # SignupForm records consent on successful signup. Pre-provisioned accounts can lack this timestamp.
    user_chat = Message.objects.filter(
        room__user_id=OuterRef('pk'), sender=Message.Sender.USER,
        created_at__gte=OuterRef('agreed_at'), created_at__lte=now,
    )
    activation = get_user_model().objects.filter(agreed_at__range=(now - timedelta(days=7), now)).aggregate(
        signups=Count('pk'),
        chatted=Count('pk', filter=Exists(user_chat)),
    )
    return {
        'as_of': now,
        'replies': replies,
        'publications': publications,
        'failed_weeks': PublicationWeek.objects.filter(generation='failed').count(),
        'failed_photos': PhotoJob.objects.filter(
            state=PhotoJob.State.FAILED, started_at__range=(day_start, now),
        ).count(),
        'delivered': delivered,
        'activation': activation,
        'participation': [chat_participation(now.astimezone(KST).date(), days) for days in (1, 7)],
    }


@require_GET
@never_cache
@login_required(login_url='/login/')
@operator
def readiness_page(request):
    return render(request, 'dashboard/readiness.html', {
        **readiness_totals(world_now()), 'character_admin_links': character_admin_links(request),
    })
