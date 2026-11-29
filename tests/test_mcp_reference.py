from email.message import Message
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import mcp_reference as mcp


class Response:
    def __init__(self, value, session=None, mime='application/json'):
        self.raw = b'' if value is None else json.dumps(value).encode()
        self.headers = Message()
        self.headers['Content-Type'] = mime
        if session:
            self.headers['Mcp-Session-Id'] = session
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, limit): return self.raw[:limit]


class MCPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.env = patch.dict('os.environ', {'BLOOD_MCP_ENABLED': '1'})
        self.env.start(); self.addCleanup(self.env.stop)
        self.now = 1000000.
        self.clock = patch.object(mcp.time, 'time', side_effect=lambda: self.now)
        self.clock.start(); self.addCleanup(self.clock.stop)
        self.sleep = patch.object(mcp.time, 'sleep', side_effect=self.advance)
        self.sleep.start(); self.addCleanup(self.sleep.stop)
        self.transport = patch.object(mcp.urllib.request, 'build_opener')
        self.opener = self.transport.start().return_value
        self.addCleanup(self.transport.stop)
        self.opener.open.side_effect = [
            Response({'jsonrpc': '2.0', 'id': 1, 'result': {'protocolVersion': '2025-03-26'}}, 'test-session'),
            Response(None),
            Response({'jsonrpc': '2.0', 'id': 2, 'result': {'content': [{'type': 'text', 'text': 'fixture'}]}})]

    def advance(self, seconds): self.now += seconds

    def lookup(self, sire='Public Sire', dam='Public Dam'):
        return mcp.check_breeding(self.directory, sire, dam)

    def state(self):
        return json.loads((self.directory / 'mcp-reference-state.json').read_text())

    def test_disabled_and_bad_inputs_never_connect(self):
        with patch.dict('os.environ', {'BLOOD_MCP_ENABLED': '0'}):
            with self.assertRaises(mcp.ReferenceError): self.lookup()
        for name in ('', 'x' * 101, 'private\nnotes', None):
            with self.assertRaises(mcp.ReferenceError): self.lookup(name)
        self.opener.open.assert_not_called()

    def test_handshake_session_fixed_tool_and_persistent_cache(self):
        result = self.lookup()
        self.assertFalse(result['cached'])
        requests = [call.args[0] for call in self.opener.open.call_args_list]
        payloads = [json.loads(request.data) for request in requests]
        self.assertEqual([p['method'] for p in payloads], ['initialize', 'notifications/initialized', 'tools/call'])
        self.assertNotIn('id', payloads[1])
        self.assertEqual(payloads[2]['params'], {'name': 'check_breeding', 'arguments': {'sire_name': 'Public Sire', 'dam_name': 'Public Dam'}})
        self.assertTrue(all(request.full_url == mcp.ENDPOINT for request in requests))
        self.assertEqual(requests[2].get_header('Mcp-session-id'), 'test-session')
        self.assertTrue(self.lookup()['cached'])
        self.assertEqual(self.opener.open.call_count, 3)
        times = self.state()['requests']
        self.assertTrue(all(b - a >= 3 for a, b in zip(times, times[1:])))
        with self.assertRaises(mcp.ReferenceError): self.lookup('Different Public Sire')
        self.assertEqual(self.opener.open.call_count, 3)

    def test_429_stops_without_retry_and_persists_retry_after(self):
        headers = Message(); headers['Retry-After'] = '7200'
        self.opener.open.side_effect = urllib.error.HTTPError(mcp.ENDPOINT, 429, 'rate limited', headers, None)
        with self.assertRaises(mcp.ReferenceError): self.lookup()
        self.assertGreaterEqual(self.state()['blocked_until'], self.now + 7200)
        self.now += 61
        with self.assertRaises(mcp.ReferenceError): self.lookup()
        self.assertEqual(self.opener.open.call_count, 1)
        self.assertEqual(len(self.state()['requests']), 1)

    def test_timeout_stops_without_retry(self):
        self.opener.open.side_effect = TimeoutError('fixture')
        with self.assertRaises(mcp.ReferenceError): self.lookup()
        self.assertEqual(self.opener.open.call_count, 1)
        self.assertGreaterEqual(self.state()['blocked_until'], self.now + 3600)

    def test_hour_and_day_budgets_include_protocol_requests(self):
        for timestamps in ([self.now - 100] * 10, [self.now - 7200] * 30):
            mcp.save(self.directory / 'mcp-reference-state.json', {'requests': timestamps})
            with self.assertRaises(mcp.ReferenceError): self.lookup()
        self.opener.open.assert_not_called()

    def test_duplicate_execution_cannot_connect(self):
        with mcp.locked(self.directory):
            with self.assertRaises(mcp.ReferenceError): self.lookup()
        self.opener.open.assert_not_called()

    def test_cache_expires_and_redirects_are_not_followed(self):
        self.lookup(); self.now += mcp.CACHE_SECONDS + 1
        self.opener.open.side_effect = mcp.ReferenceError('redirect')
        with self.assertRaises(mcp.ReferenceError): self.lookup()
        self.assertEqual(self.opener.open.call_count, 4)
        with self.assertRaises(mcp.ReferenceError): mcp.NoRedirect().redirect_request(None)

    def test_sse_and_malformed_responses(self):
        result = mcp.decode_response(b'data: {"jsonrpc":"2.0","id":2,"result":{}}\n\n', 'text/event-stream')
        self.assertEqual(result['id'], 2)
        self.opener.open.side_effect = [Response(['invalid'])]
        with self.assertRaises(mcp.ReferenceError): self.lookup()
        self.assertGreaterEqual(self.state()['blocked_until'], self.now + 3600)

    def test_http_failures_and_tool_errors_stop_without_retry(self):
        for code in (401, 403, 500, 503):
            with self.subTest(code=code):
                (self.directory / 'mcp-reference-state.json').unlink(missing_ok=True)
                self.opener.open.reset_mock()
                self.opener.open.side_effect = urllib.error.HTTPError(mcp.ENDPOINT, code, 'fixture', Message(), None)
                with self.assertRaises(mcp.ReferenceError): self.lookup()
                self.assertEqual(self.opener.open.call_count, 1)
                self.assertGreaterEqual(self.state()['blocked_until'], self.now + 3600)
        (self.directory / 'mcp-reference-state.json').unlink()
        self.opener.open.side_effect = [
            Response({'id': 1, 'result': {'protocolVersion': '2025-03-26'}}), Response(None),
            Response({'id': 2, 'result': {'isError': True}})]
        with self.assertRaises(mcp.ReferenceError): self.lookup()
        self.assertGreaterEqual(self.state()['blocked_until'], self.now + 3600)

    def test_oversized_response_stops_without_retry(self):
        response = Response(None)
        response.raw = b'x' * (mcp.MAX_BYTES + 1)
        self.opener.open.side_effect = [response]
        with self.assertRaises(mcp.ReferenceError): self.lookup()
        self.assertEqual(self.opener.open.call_count, 1)
        self.assertGreaterEqual(self.state()['blocked_until'], self.now + 3600)
