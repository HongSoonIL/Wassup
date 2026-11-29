"""Read a bounded JSON object from a single Responses API assistant message."""

import json
from http.client import HTTPException
from urllib.request import Request, urlopen

from django.conf import settings

from llm.transport import observe_provider_call


MAX_RESPONSE_BYTES = 64 * 1024


class StructuredOutputError(RuntimeError):
    pass


def _response_object(data):
    if not isinstance(data, dict) or data.get('status') != 'completed':
        raise StructuredOutputError('Incomplete structured response.')
    output = data.get('output')
    if not isinstance(output, list) or not all(isinstance(item, dict) for item in output):
        raise StructuredOutputError('Invalid structured output.')
    messages = [item for item in output if item.get('type') != 'reasoning']
    if len(messages) != 1 or messages[0].get('type') != 'message' or messages[0].get('role') != 'assistant':
        raise StructuredOutputError('Missing assistant structured message.')
    content = messages[0].get('content')
    if messages[0].get('status') != 'completed' or not isinstance(content, list) or len(content) != 1:
        raise StructuredOutputError('Incomplete assistant structured message.')
    part = content[0]
    if isinstance(part, dict) and part.get('type') == 'refusal':
        return None
    if not isinstance(part, dict) or part.get('type') != 'output_text' or not isinstance(part.get('text'), str):
        raise StructuredOutputError('Missing structured output text.')
    result = json.loads(part['text'])
    if not isinstance(result, dict):
        raise StructuredOutputError('Invalid structured fields.')
    return result


def request_object(context, instructions, schema, name, *, options, purpose, max_tokens, timeout=12, opener=urlopen):
    if settings.LLM_BACKEND != 'openai' or not settings.LLM_API_KEY or not options['model']:
        raise StructuredOutputError('Invalid structured backend configuration.')
    payload = {
        **options,
        'store': False,
        'max_output_tokens': max_tokens,
        'instructions': instructions,
        'input': json.dumps(context, ensure_ascii=False),
        'text': {'format': {'type': 'json_schema', 'name': name, 'strict': True, 'schema': schema}},
    }
    request = Request(
        'https://api.openai.com/v1/responses', data=json.dumps(payload).encode(),
        headers={'Authorization': 'Bearer ' + settings.LLM_API_KEY, 'Content-Type': 'application/json'},
    )
    try:
        with observe_provider_call(purpose, options['model']) as observe:
            with opener(request, timeout=timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise StructuredOutputError('Oversized structured response.')
            result = json.loads(raw)
            observe(result)
        return _response_object(result)
    except (OSError, HTTPException, ValueError, RecursionError) as error:
        raise StructuredOutputError('Could not read structured response.') from error
