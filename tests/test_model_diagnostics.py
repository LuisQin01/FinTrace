"""Sanitized diagnostics; local/synthetic transport, never provider quality."""
import asyncio
import json

import httpx
import pytest

from fintrace.model import ModelClient, ModelError
from fintrace.config import Settings
from fintrace.runs import RunStore
from fintrace.service import InvestigationService


@pytest.mark.parametrize('error_type,phase', [
    (httpx.ConnectTimeout, 'connect'), (httpx.ReadTimeout, 'read'),
    (httpx.WriteTimeout, 'write'), (httpx.PoolTimeout, 'pool'),
])
async def test_timeout_diagnostics_preserve_phase_without_sensitive_details(error_type, phase):
    async def handler(request):
        raise error_type('SYNTHETIC_PRIVATE_EXCEPTION https://secret.invalid/?token=test')

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        model = ModelClient('https://example.invalid/v1', 'SYNTHETIC_PRIVATE_KEY', 'test-model', http=http)
        with pytest.raises(ModelError) as caught:
            await model.plan('虚构问题')
    error = caught.value
    assert error.code == 'model_timeout' and error.retryable
    assert getattr(error, 'diagnostics', {}) == {'timeout_phase': phase}
    assert 'PRIVATE' not in str(error) + json.dumps(error.diagnostics)


@pytest.mark.parametrize('send_headers,phase', [(False, 'response_headers'), (True, 'response_body')])
async def test_real_local_http_timeout_identifies_receive_stage(send_headers, phase):
    release = asyncio.Event()
    handlers = set()

    async def handle(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        try:
            headers = await reader.readuntil(b'\r\n\r\n')
            length = next(int(line.split(b':', 1)[1]) for line in headers.split(b'\r\n')
                          if line.lower().startswith(b'content-length:'))
            await reader.readexactly(length)
            if send_headers:
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{')
                await writer.drain()
            await release.wait()
        finally:
            writer.close()
            await writer.wait_closed()
            handlers.discard(task)

    server = await asyncio.start_server(handle, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2, read=0.08), trust_env=False) as http:
            model = ModelClient(f'http://127.0.0.1:{port}/v1', 'SYNTHETIC_PRIVATE_KEY', 'test-model', http=http)
            with pytest.raises(ModelError) as caught:
                await model.plan('虚构问题')
        assert caught.value.code == 'model_timeout'
        assert caught.value.diagnostics == {'timeout_phase': 'read', 'transport_phase': phase}
    finally:
        release.set()
        server.close()
        await server.wait_closed()
        await asyncio.gather(*handlers)


async def test_each_timeout_attempt_is_persisted_and_survives_reopen(tmp_path):
    requests = []

    async def handler(request):
        requests.append(request)
        await request.extensions['trace']('http11.receive_response_headers.started',
                                          {'headers': 'SYNTHETIC_PRIVATE_HEADER'})
        raise httpx.ReadTimeout('SYNTHETIC_PRIVATE_EXCEPTION')

    store = RunStore(tmp_path / 'runs.sqlite3')
    run = store.create(question='虚构问题', snapshot_id='test', mode='fixture_model', generation_id='test')
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            model = ModelClient('https://example.invalid/v1', 'SYNTHETIC_PRIVATE_KEY', 'test-model', http=http)
            await InvestigationService(Settings(tmp_path), object(), store, model=model).execute(run['run_id'], [])
    finally:
        store.close()
    reopened = RunStore(tmp_path / 'runs.sqlite3')
    try:
        final = reopened.get(run['run_id'])
    finally:
        reopened.close()
    assert len(requests) == 2
    assert final['status'] == 'failed' and final['result'] is None
    attempts = [e for e in final['events'] if e['tool'] == 'model_call_finished']
    assert len(attempts) == 2
    for number, event in enumerate(attempts, 1):
        assert event['stage'] == 'intent' and event['attempt'] == number
        assert event['outcome'] == 'failed' and event['code'] == 'model_timeout'
        assert type(event['duration_ms']) is int and event['duration_ms'] >= 0
        assert event['diagnostics'] == {'timeout_phase': 'read', 'transport_phase': 'response_headers'}
    assert final['error']['diagnostics'] == attempts[-1]['diagnostics']
    assert 'PRIVATE' not in json.dumps(final)


@pytest.mark.parametrize('status,code,retryable', [(429, 'model_http_error', True), (200, 'invalid_model_response', False)])
async def test_http_rejection_and_invalid_response_keep_only_status(status, code, retryable):
    async def handler(request):
        return httpx.Response(status, json={'choices': [{'message': {
            'content': 'SYNTHETIC_PRIVATE_BODY', 'reasoning_content': 'SYNTHETIC_PRIVATE_REASONING'}}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        model = ModelClient('https://example.invalid/v1', 'test-key', 'test-model', http=http)
        with pytest.raises(ModelError) as caught:
            await model.plan('虚构问题')
    assert caught.value.code == code and caught.value.retryable == retryable
    assert caught.value.diagnostics == {'http_status': status}
    assert 'PRIVATE' not in str(caught.value) + json.dumps(caught.value.diagnostics)


def test_diagnostics_allowlist_drops_unknown_and_invalid_values():
    error = ModelError('test', '测试', diagnostics={
        'headers': {'Authorization': 'SYNTHETIC_PRIVATE_KEY'}, 'timeout_phase': [],
        'transport_phase': 'SYNTHETIC_PRIVATE_PHASE', 'http_status': True,
        'response': 'SYNTHETIC_PRIVATE_BODY', 'exception': 'SYNTHETIC_PRIVATE_EXCEPTION'})
    assert error.diagnostics == {}


async def test_transport_stage_is_request_local_and_trace_payload_never_used():
    calls = 0

    class ForbiddenTracePayload(dict):
        def get(self, *args):
            raise AssertionError('trace info must not be inspected')
        def __getitem__(self, key):
            raise AssertionError('trace info must not be inspected')

    async def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            await request.extensions['trace']('connection.start_tls.started', ForbiddenTracePayload())
            await request.extensions['trace']('connection.SYNTHETIC_PRIVATE_EVENT.started', ForbiddenTracePayload())
            raise httpx.ConnectError('SYNTHETIC_PRIVATE_TLS_ERROR')
        raise httpx.TimeoutException('SYNTHETIC_PRIVATE_UNKNOWN_TIMEOUT')

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        model = ModelClient('https://example.invalid/v1', 'test-key', 'test-model', http=http)
        with pytest.raises(ModelError) as first:
            await model.plan('虚构问题')
        with pytest.raises(ModelError) as second:
            await model.plan('虚构问题')
    assert first.value.code == 'model_unreachable'
    assert first.value.diagnostics == {'transport_phase': 'tls'}
    assert second.value.diagnostics == {'timeout_phase': 'unknown'}
