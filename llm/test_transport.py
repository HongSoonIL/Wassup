from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test import SimpleTestCase, TestCase

from .models import ProviderCall
from .transport import observe_provider_call


class ProviderTelemetryTests(TestCase):
    def test_records_only_explicit_numeric_usage_and_usd(self):
        with observe_provider_call('image', 'example-model') as observe:
            observe({'data': [{'b64_json': 'private-image'}], 'usage': {
                'input_tokens': 13, 'output_tokens': 0, 'total_tokens': 13,
                'input_tokens_details': {'secret': 'private-detail'}, 'cost_usd': 0,
            }})
        with observe_provider_call('memory', 'example-model') as observe:
            observe({'status': 'incomplete', 'output': 'private-content', 'cost_usd': 0.000002,
                     'usage': {'input_tokens': True, 'output_tokens': '3', 'total_tokens': -1}})
        with observe_provider_call('weekly', 'example-model') as observe:
            observe({'status': 'completed', 'cost': 3, 'cost_usd': float('nan')})

        image, memory, weekly = ProviderCall.objects.order_by('pk')
        self.assertEqual((image.failed, image.input_tokens, image.output_tokens, image.total_tokens, image.cost_usd),
                         (False, 13, 0, 13, Decimal('0')))
        self.assertEqual((memory.failed, memory.input_tokens, memory.output_tokens, memory.total_tokens, memory.cost_usd),
                         (True, None, None, None, Decimal('0.000002')))
        self.assertIsNone(weekly.cost_usd)
        self.assertNotIn('private-', str(list(ProviderCall.objects.values())))

    def test_failed_insert_preserves_provider_exception_and_callers_transaction(self):
        def unavailable(execute, sql, params, many, context):
            if sql.startswith('INSERT INTO "llm_providercall"'):
                # Exercise a real SQL error which requires a savepoint rollback on PostgreSQL.
                sql, params = 'SELECT missing_telemetry_column', None
            return execute(sql, params, many, context)

        with (
            connection.execute_wrapper(unavailable),
            self.assertLogs('llm.transport', level='WARNING') as logs,
            self.assertRaisesRegex(TimeoutError, 'private-error'),
            observe_provider_call('proactive', 'example-model'),
        ):
            raise TimeoutError('private-error')
        self.assertNotIn('private-error', str(logs.output))
        self.assertFalse(ProviderCall.objects.exists())


class StandaloneTelemetryTests(SimpleTestCase):
    def test_does_not_connect_to_database_for_live_eval(self):
        with patch('llm.transport.connections') as connections:
            db = connections.__getitem__.return_value
            db.connection = None
            with observe_provider_call('proactive', 'example-model') as observe:
                observe({'status': 'completed'})
            self.assertEqual(db.mock_calls, [])
