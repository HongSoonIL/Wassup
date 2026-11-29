"""Best-effort counters for provider attempts made by the running application."""

import logging
import re
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from decimal import Decimal
from time import monotonic

from django.apps import apps
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connections, transaction


logger = logging.getLogger(__name__)
MODEL_NAME = re.compile(r'[a-zA-Z0-9_.-]{1,120}')


def _token_count(value):
    if type(value) is int and 0 <= value < 2 ** 63:
        return value
    return None


def _usd(value):
    if type(value) not in (int, float):
        return None
    amount = Decimal(str(value))
    # Keep unknown values null, including amounts this field could only store by rounding.
    if amount.is_finite() and 0 <= amount < 10 ** 12 and amount == amount.quantize(Decimal('0.000000000001')):
        return amount
    return None


def _record(purpose, model, started_at, elapsed_ms, result):
    try:
        if not apps.ready or not apps.is_installed('llm'):
            return
        db = connections[DEFAULT_DB_ALIAS]
        # Application workers already used the DB to claim their work. A standalone
        # model evaluation should never open a DB connection just for telemetry.
        if db.connection is None:
            return
        from .models import ProviderCall

        if purpose not in ProviderCall.Purpose.values:
            return
        if purpose == ProviderCall.Purpose.IMAGE:
            failed = not isinstance(result, dict) or not isinstance(result.get('data'), list)
        else:
            failed = not isinstance(result, dict) or result.get('status') != 'completed'
        result = result if isinstance(result, dict) else {}
        usage = result.get('usage')
        usage = usage if isinstance(usage, dict) else {}
        cost_usd = _usd(result.get('cost_usd'))
        if cost_usd is None:
            cost_usd = _usd(usage.get('cost_usd'))
        # A savepoint isolates insert failures if the caller has a transaction open.
        with transaction.atomic(using=db.alias) if db.in_atomic_block else nullcontext():
            ProviderCall.objects.using(db.alias).create(
                purpose=purpose,
                model=model if isinstance(model, str) and MODEL_NAME.fullmatch(model) else 'unknown',
                started_at=started_at,
                elapsed_ms=elapsed_ms,
                failed=failed,
                input_tokens=_token_count(usage.get('input_tokens')),
                output_tokens=_token_count(usage.get('output_tokens')),
                total_tokens=_token_count(usage.get('total_tokens')),
                cost_usd=cost_usd,
            )
    except DatabaseError:
        logger.warning('Could not record provider call telemetry.')
    except Exception:
        logger.debug('Could not record provider call telemetry.')


@contextmanager
def observe_provider_call(purpose, model):
    """Observe a single HTTP attempt through JSON decoding, before app output validation."""
    started_at = datetime.now(timezone.utc)
    started = monotonic()
    result = None

    def observed(payload):
        nonlocal result
        result = payload

    try:
        yield observed
    finally:
        _record(purpose, model, started_at, round((monotonic() - started) * 1000), result)
