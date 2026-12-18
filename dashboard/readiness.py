from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count, DateField, Exists, ExpressionWrapper, F, OuterRef, Q, Sum
from django.db.models.functions import TruncDate
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from chat.models import Message, ReplyBubble, ReplyPlan
from chat.views import json_response
from llm.models import ProviderCall
from world.clock import world_now
from world.models import FeedPost, PublicationWeek
from world.publication_models import PhotoJob

from .admin import character_admin_links
from .studio import publisher_page, render_studio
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


def weekly_chat_accounts(now):
    """Count accounts with a retained user message on at least three of seven Seoul dates."""
    today = now.astimezone(KST).date()
    start = datetime.combine(today - timedelta(days=6), time.min, tzinfo=KST)
    return (
        Message.objects.filter(
            sender=Message.Sender.USER,
            kind__in=(Message.Kind.TEXT, Message.Kind.PHOTO),
            created_at__range=(start, now),
            room__user__is_staff=False,
            room__user__is_superuser=False,
        )
        .values('room__user_id')
        .annotate(chat_days=Count(TruncDate('created_at', tzinfo=KST), distinct=True))
        .filter(chat_days__gte=3)
        .order_by()
        .count()
    )


def model_usage(now):
    today_start = datetime.combine(now.astimezone(KST).date(), time.min, tzinfo=KST)
    observed = ProviderCall.objects.filter(started_at__lte=now)
    labels = dict(ProviderCall.Purpose.choices)

    def window(start):
        groups = observed.filter(started_at__gte=start).values('purpose', 'model').annotate(
            calls=Count('pk'),
            failed=Count('pk', filter=Q(failed=True)),
            avg_ms=Avg('elapsed_ms'),
            input_tokens=Sum('input_tokens'),
            output_tokens=Sum('output_tokens'),
            total_tokens=Sum('total_tokens'),
            reported_costs=Count('cost_usd'),
            cost_usd=Sum('cost_usd'),
        ).order_by('purpose', 'model')
        return {
            'since': start,
            'models': [{**row, 'purpose_label': labels[row['purpose']]} for row in groups],
        }

    return {
        'first_observed_at': observed.order_by('started_at').values_list('started_at', flat=True).first(),
        'last_24h': window(now - timedelta(days=1)),
        'today_kst': window(today_start),
    }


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
        'weekly_chat_accounts': weekly_chat_accounts(now),
        'participation': [chat_participation(now.astimezone(KST).date(), days) for days in (1, 7)],
        'model_usage': model_usage(now),
    }


@require_GET
@never_cache
@login_required(login_url='/login/')
@publisher_page
@operator
def readiness_page(request):
    return render_studio(request, 'dashboard/readiness.html', {
        **readiness_totals(world_now()), 'character_admin_links': character_admin_links(request),
    })


@require_GET
@never_cache
@operator
def monitor(request):
    return json_response(readiness_totals(world_now()))
