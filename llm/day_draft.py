"""Propose an editable diary and at most one change to a flexible time slot."""

from django.conf import settings
from django.core.exceptions import ValidationError

from config.llm import model_options
from llm.structured import StructuredOutputError, request_object


INSTRUCTIONS = """한국 대학생 AI 친구의 하루를 기획한다. 입력은 운영자가 검토할 공유 세계의 자료다.
이름, 전공, 성격, 기본 일과와 승인된 게시물의 사건·시간을 지킨다. 이전 일기에서 끝나지 않은 일은
자연스러울 때만 이어 간다. 오로지 이 인물의 하루에 작고 구체적인 사건을 하나 정한다.
기획할 날, 과거 기록, 학사 일정을 구분하고 사용자가 같이 있었다는 이야기나 개인사를 만들지 않는다.
diary는 캐릭터가 하루를 마치며 1인칭으로 적은 짧은 한국어 일기다. 한 일과 결과가 드러나게
두세 문장으로 쓴다. 제목, 마크다운, 독자에게 하는 질문은 생략한다. 기존 초안에 구체적인 사실이
있으면 살리되, 같은 문구를 날짜마다 반복하지 않는다. slots는 0부터 번호를 매긴 시간순 일과다.
특별히 바꿀 일이 없다면 change는 null이다. 필요할 때만 eligible_indexes 안의 한 칸을 골라
활동(activity)과 상태(state)를 제안한다. 앞뒤 칸의 시간, 기존 수면·수업·집중 일정은 유지한다.
일기는 지난 뒤에 회상할 기록이고, 채팅 상대의 요청이나 대화를 대신 작성하지 않는다."""

CHANGE = {
    'type': 'object',
    'properties': {
        'index': {'type': 'integer'},
        'activity': {'type': 'string', 'maxLength': 100},
        'state': {'type': 'string', 'enum': ['free', 'moving', 'leisure', 'focus']},
    },
    'required': ['index', 'activity', 'state'],
    'additionalProperties': False,
}
SCHEMA = {
    'type': 'object',
    'properties': {'diary': {'type': 'string', 'maxLength': 900},
                   'change': {'anyOf': [CHANGE, {'type': 'null'}]}},
    'required': ['diary', 'change'],
    'additionalProperties': False,
}


def propose_day(context):
    if settings.LLM_BACKEND == 'fake':
        return {'diary': context['draft_diary'], 'slots': context['slots']}
    try:
        result = request_object(context, INSTRUCTIONS, SCHEMA, 'day_draft', options=model_options('weekly'),
                                purpose='day_draft', max_tokens=1000, timeout=15)
    except StructuredOutputError as exc:
        raise ValidationError('AI 제안을 받지 못했어요. 저장한 초안에서 다시 시도해 주세요.') from exc
    if not isinstance(result, dict) or set(result) != {'diary', 'change'}:
        raise ValidationError('일기 제안을 읽지 못했어요.')
    diary = result['diary']
    if not isinstance(diary, str) or not 1 <= len(diary.strip()) <= 900 or '\x00' in diary:
        raise ValidationError('일기 본문을 확인할 수 없어요.')
    slots = [dict(slot) for slot in context['slots']]
    change = result['change']
    if change is not None:
        if (not isinstance(change, dict) or set(change) != {'index', 'activity', 'state'}
                or type(change['index']) is not int or change['index'] not in context['eligible_indexes']
                or change['state'] not in ('free', 'moving', 'leisure', 'focus')
                or not isinstance(change['activity'], str) or not 1 <= len(change['activity'].strip()) <= 100):
            raise ValidationError('제안한 일정이 기존 시간표와 맞지 않아요.')
        slots[change['index']].update(activity=change['activity'].strip(), state=change['state'])
    return {'diary': diary.strip(), 'slots': slots}
