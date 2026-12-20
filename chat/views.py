"""채팅 REST API (설계서 3.6절, 부록 B).

화면용 API라 세션 로그인과 CSRF를 그대로 쓴다.
- 로그인 안 함 → 401
- 남의 채팅방 → 403
- 없는 채팅방 → 404
일반 답장은 실시간 이벤트로 보내며 안전 안내는 전송 응답에서도 바로 제공한다.

CSRF: GET 응답이 csrftoken 쿠키를 심어 준다. 화면 JS는 POST, PATCH, DELETE 요청에 그 값을
X-CSRFToken 헤더에 담아 보내야 한다. 없으면 Django가 403을 돌려준다.
"""
import json
from functools import wraps
from uuid import UUID

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, OuterRef, Q, Subquery
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from accounts.private_photos import normalize_photo, private_photo_response
from .history import HistoryChanged, clear_locked_room
from .models import Friendship, Message, ReplyBubble, ReplyPlan
from world.clock import active_slot_value, routine_at, world_now
from world.publication import published_posts
from world.models import Character, FeedPost
from .quota import DailyLimitReached
from .replies import accept_message
from .serialization import iso, message_json, public_character_json, quote_json

MESSAGE_MAX_LENGTH = 1000
PAGE_SIZE = 30
PAGE_SIZE_MAX = 100


def json_response(data, status=200):
    # 한글을 \uXXXX로 바꾸지 않고 그대로 내보낸다 (브라우저·curl에서 바로 읽힌다)
    return JsonResponse(data, status=status, json_dumps_params={'ensure_ascii': False})


def error(status, detail):
    return json_response({'detail': detail}, status=status)


def form_text(value):
    """Browsers send a line break in a form field as CRLF, but inputs count it as one character."""
    return value.replace('\r\n', '\n') if isinstance(value, str) else value


def login_required_json(view):
    """로그인 페이지로 보내는 대신 401 JSON을 돌려준다."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return error(401, '로그인이 필요해요.')
        return view(request, *args, **kwargs)

    return wrapper


def get_own_room(request, room_id, *, lock=False):
    """없으면 404, 남의 방이면 None을 돌려준다 (호출한 쪽에서 403)."""
    rooms = Friendship.objects.select_for_update() if lock else Friendship.objects.all()
    room = get_object_or_404(rooms, pk=room_id)
    return room if room.user_id == request.user.id else None


def chat_runtime_context(user):
    return {
        'sample_replies': settings.DEBUG and settings.LLM_BACKEND == 'fake',
        'break_reminder': user.pk if user.usage_time_alert else None,
    }


@require_GET
@login_required
@ensure_csrf_cookie
def chat_page(request, room_id):
    room = get_own_room(request, room_id)
    if room is None:
        # Same page as a deleted room, so another member's room number reveals nothing.
        raise Http404
    source = request.GET.get('source_post')
    quote = None
    if source is not None:
        valid = source.isascii() and source.isdigit() and len(source) <= 19 and 0 < int(source) < 2**63
        post = published_posts(room.character_id, world_now()).filter(pk=int(source)).first() if valid else None
        quote = quote_json(post) if post else {'status': 'unavailable'}
    return render(request, 'chat/room.html', {
        'room_id': room.pk, 'initial_quote': quote,
        **chat_runtime_context(request.user),
    })


@require_GET
@login_required
def from_post(request, post_id):
    post = get_object_or_404(FeedPost, pk=post_id, state='published', published_at__lte=world_now())
    room = get_object_or_404(Friendship, user=request.user, character_id=post.character_id)
    return redirect(f'/chat/{room.pk}/?source_post={post.pk}')


@require_GET
@ensure_csrf_cookie
@login_required_json
def character_list(request):
    my_room = Friendship.objects.filter(user=request.user, character_id=OuterRef('pk'))
    characters = Character.objects.annotate(room_id=Subquery(my_room.values('pk')[:1]))
    return json_response({
        'characters': [{**public_character_json(c), 'room_id': c.room_id} for c in characters],
    })


def add_friend(request):
    try:
        body = json.loads(request.body)
    except (ValueError, RecursionError):
        return error(400, 'JSON 형식이 아니에요.')
    character_id = body.get('character_id') if isinstance(body, dict) else None
    if type(character_id) is not int or not 0 < character_id < 2**63:
        return error(400, 'character_id는 양의 정수여야 해요.')
    if not Character.objects.filter(pk=character_id).exists():
        return error(404, '캐릭터를 찾을 수 없어요.')
    room, created = Friendship.objects.get_or_create(user=request.user, character_id=character_id)
    return json_response({'room_id': room.pk}, status=201 if created else 200)


@require_http_methods(['GET', 'POST'])
@never_cache
@ensure_csrf_cookie
@login_required_json
def friend_list(request):
    """POST로 친구를 추가하고, GET은 안 읽은 수와 마지막 메시지를 최근 대화 순으로 돌려준다."""
    if request.method == 'POST':
        return add_friend(request)

    last_message_id = Subquery(
        Message.objects.filter(room=OuterRef('pk')).order_by('-id').values('id')[:1]
    )
    active_slot = active_slot_value(world_now(), 'activity', OuterRef('character_id'))
    rooms = list(
        Friendship.objects.filter(user=request.user)
        .select_related('character')
        .annotate(
            last_message_id=last_message_id,
            current_activity=active_slot,
            unread_count=Count(
                'messages',
                filter=Q(messages__sender=Message.Sender.CHARACTER, messages__read_at__isnull=True),
            ),
        )
        .order_by(F('last_message_id').desc(nulls_last=True), '-created_at')
    )
    last_messages = Message.objects.select_related('source_post', 'attachment_post__photo', 'room').in_bulk(
        [r.last_message_id for r in rooms if r.last_message_id]
    )

    friends = []
    for room in rooms:
        last = last_messages.get(room.last_message_id)
        friends.append({
            'room_id': room.id,
            'history_revision': room.history_revision,
            'character': public_character_json(room.character),
            'current_activity': room.current_activity,
            'last_message': message_json(last) if last else None,
            'unread_count': room.unread_count,
        })
    return json_response({'friends': friends})


@require_http_methods(['GET', 'PATCH', 'DELETE'])
@never_cache
@ensure_csrf_cookie
@login_required_json
@transaction.atomic
def friend_detail(request, room_id):
    # Settings changes and cascades share the room lock taken by message, memory and reply writers.
    room = get_own_room(request, room_id, lock=request.method != 'GET')
    if room is None:
        return error(403, '내 채팅방이 아니에요.')
    if request.method == 'DELETE':
        room.delete()
        return HttpResponse(status=204)
    if request.method == 'PATCH':
        try:
            body = json.loads(request.body)
        except (ValueError, RecursionError):
            return error(400, 'JSON 형식이 아니에요.')
        if not isinstance(body, dict) or set(body) != {'proactive_enabled'} or type(body['proactive_enabled']) is not bool:
            return error(400, 'proactive_enabled 값은 true나 false로 보내 주세요.')
        if room.proactive_enabled != body['proactive_enabled']:
            room.proactive_enabled = body['proactive_enabled']
            room.proactive_revision += 1
            room.save(update_fields=['proactive_enabled', 'proactive_revision'])
    return json_response({'proactive_enabled': room.proactive_enabled})


@require_http_methods(['GET', 'DELETE'])
@never_cache
@ensure_csrf_cookie
@login_required_json
@transaction.atomic
def room_history(request, room_id):
    room = get_own_room(request, room_id, lock=request.method == 'DELETE')
    if room is None:
        return error(403, '내 채팅방이 아니에요.')
    if request.method == 'GET':
        return json_response({'history_revision': room.history_revision})
    expected = history_revision_header(request, default=None)
    if expected is None:
        return error(400, '삭제할 대화 기록을 다시 확인해 주세요.')
    if expected > room.history_revision:
        return history_changed(room.history_revision)
    if expected == room.history_revision:
        clear_locked_room(room)
    # A repeated request for an older revision cannot erase new messages.
    return json_response({'history_revision': room.history_revision})


def history_revision_header(request, *, default):
    revision = request.headers.get('X-Chat-History-Revision')
    if revision is None:
        return default
    if len(revision) <= 19 and revision.isascii() and revision.isdecimal() and int(revision) < 2**63:
        return int(revision)
    return None


def history_changed(revision):
    return json_response({'history_revision': revision, 'detail': '대화 기록이 삭제됐어요. 새 메시지를 작성해 주세요.'},
                         status=409)


@require_http_methods(['GET', 'POST'])
@never_cache
@ensure_csrf_cookie
@login_required_json
def room_messages(request, room_id):
    """GET: 이전 대화 불러오기 / POST: 메시지 보내기."""
    room = get_own_room(request, room_id)
    if room is None:
        return error(403, '내 채팅방이 아니에요.')
    if request.method == 'POST':
        return send_message(request, room)
    # Photo availability checks can involve storage I/O. Verify the snapshot's
    # revision afterward so reads don't hold the room lock during that work.
    for _ in range(2):
        response = list_messages(request, room)
        latest = get_object_or_404(Friendship.objects.only('history_revision'), pk=room.pk).history_revision
        if latest == room.history_revision:
            return response
        room.history_revision = latest
    return history_changed(latest)


def send_message(request, room):
    """Accept JSON text or a multipart message with one private photo."""
    multipart = request.content_type == 'multipart/form-data'
    upload = None
    if multipart:
        body = request.POST
        uploads = request.FILES.getlist('photo')
        if len(uploads) > 1 or set(request.FILES) - {'photo'}:
            return error(400, '사진은 한 번에 한 장만 보낼 수 있어요.')
        if 'photo' in body:
            return error(400, '사진 파일을 선택해 주세요.')
        upload = uploads[0] if uploads else None
    else:
        try:
            body = json.loads(request.body)
        except (ValueError, RecursionError):
            return error(400, 'JSON 형식이 아니에요.')
    text = body.get('text', '') if isinstance(body, dict) else None
    if multipart:
        text = form_text(text)
    if not isinstance(text, str) or (not text.strip() and upload is None):
        return error(400, 'text를 입력해 주세요.')
    if len(text) > MESSAGE_MAX_LENGTH:
        return error(400, f'메시지는 {MESSAGE_MAX_LENGTH}자까지 보낼 수 있어요.')
    if '\x00' in text or any('\ud800' <= char <= '\udfff' for char in text):
        return error(400, '메시지에 저장할 수 없는 문자가 있어요.')

    source_id = body.get('source_post_id')
    if multipart and source_id and source_id.isascii() and source_id.isdecimal() and len(source_id) <= 19:
        source_id = int(source_id)
    if 'source_post_id' in body and (type(source_id) is not int or not 0 < source_id < 2**63):
        return error(400, 'source_post_id는 양의 정수여야 해요.')
    client_id = request.headers.get('Idempotency-Key', body.get('client_message_id'))
    if client_id is not None:
        try:
            client_id = UUID(str(client_id))
        except ValueError:
            return error(400, '메시지 전송 번호를 확인해 주세요.')
    try:
        revision = history_revision_header(request, default=0)
        if revision is None:
            return error(400, '전송할 대화 기록을 다시 확인해 주세요.')
        if revision != room.history_revision:
            return history_changed(room.history_revision)
        photo = normalize_photo(upload) if upload is not None else None
        message = accept_message(room.id, text, source_id, photo=photo, client_message_id=client_id,
                                 history_revision=revision)
    except HistoryChanged as exc:
        return history_changed(exc.revision)
    except ValidationError as exc:
        return error(400, exc.messages[0])
    except Friendship.DoesNotExist:
        return error(404, '채팅방을 찾을 수 없어요.')
    except FeedPost.DoesNotExist:
        return error(404, '이 게시물을 인용할 수 없어요.')
    except DailyLimitReached as exc:
        response = error(429, f'오늘 보낼 수 있는 메시지 {settings.CHAT_DAILY_MESSAGE_LIMIT}개를 모두 보냈어요. 한국 시간 자정부터 다시 보낼 수 있어요.')
        response['Retry-After'] = str(exc.retry_after)
        return response
    receipt = {'id': message.id, 'status': message.status, 'created_at': iso(message.created_at)}
    if message.read_at:
        receipt['read_at'] = iso(message.read_at)
        reply = getattr(message, 'support_reply', None)
        if reply:
            receipt.update(immediate_reply=message_json(reply), source_post=message_json(message)['source_post'])
    return json_response(receipt, status=201)


@require_GET
@never_cache
@login_required_json
def room_photo(request, room_id, message_id):
    message = get_object_or_404(
        Message, pk=message_id, room_id=room_id, room__user=request.user,
        sender=Message.Sender.USER, kind=Message.Kind.PHOTO,
    )
    return private_photo_response(message.user_photo)


def list_messages(request, room):
    """GET /api/rooms/{id}/messages/?before=<메시지 id>&limit=30

    before보다 오래된 메시지를 최근 것부터 limit개 가져와 오래된 순으로 돌려준다.
    before가 없으면 가장 최근 메시지부터 가져온다.
    """
    try:
        before = int(request.GET['before']) if 'before' in request.GET else None
        limit = int(request.GET.get('limit', PAGE_SIZE))
    except ValueError:
        return error(400, 'before와 limit은 숫자여야 해요.')
    if limit < 1:
        return error(400, 'limit은 1 이상이어야 해요.')
    limit = min(limit, PAGE_SIZE_MAX)

    qs = room.messages.select_related('source_post', 'attachment_post__photo', 'room').order_by('-id')
    if before is not None:
        qs = qs.filter(id__lt=before)
    page = list(qs[:limit + 1])  # 하나 더 가져와서 더 있는지 본다
    has_more = len(page) > limit
    page = page[:limit]
    page.reverse()
    data = {'messages': [message_json(m) for m in page], 'has_more': has_more, 'history_revision': room.history_revision}
    if before is None:
        now = world_now()
        expires = room.reply_plans.filter(status=ReplyPlan.Status.READY, typing_at__lte=now,
                                          reply_at__gt=now).values_list('reply_at', flat=True).first()
        if expires is None:
            expires = room.reply_plans.filter(status=ReplyPlan.Status.READ, tentative_typing_at__isnull=True,
                                              tentative_typing_until__gt=now).values_list('tentative_typing_until', flat=True).first()
        if expires is None:
            expires = ReplyBubble.objects.filter(
                plan__room=room, status=ReplyBubble.Status.TYPING, typing_at__lte=now, deliver_at__gt=now,
            ).values_list('deliver_at', flat=True).first()
        slot = routine_at(room.character, now)
        data.update(typing_until=iso(expires, timespec='milliseconds'), current_activity=slot.activity if slot else None)
    return json_response(data)


@require_POST
@never_cache
@login_required_json
@transaction.atomic
def read_received(request, room_id):
    room = get_own_room(request, room_id, lock=True)
    if room is None:
        return error(403, '내 채팅방이 아니에요.')
    try:
        body = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return error(400, 'JSON 형식이 아니에요.')
    through = body.get('through_id') if isinstance(body, dict) else None
    if type(through) is not int or not 0 < through < 2**63:
        return error(400, '읽은 메시지를 확인해 주세요.')
    incoming = room.messages.filter(sender=Message.Sender.CHARACTER)
    if not incoming.filter(pk=through).exists():
        return error(404, '받은 메시지를 찾을 수 없어요.')
    incoming.filter(pk__lte=through, read_at__isnull=True).update(read_at=world_now())
    return json_response({'unread_count': incoming.filter(read_at__isnull=True).count()})
