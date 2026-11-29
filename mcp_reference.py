"""Opt-in, manually requested single-pair lookups against the published DS2 MCP."""
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import ssl
import time
import urllib.error
import urllib.request

ENDPOINT = 'https://ds2.yublog.com/mcp/'
INFO_URL = 'https://ds2.yublog.com/info/mcp.php'
CACHE_SECONDS = 86400
MAX_BYTES = 1_000_000


class ReferenceError(ValueError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ReferenceError('転送を要求されたため接続を停止しました。')


def enabled():
    return os.environ.get('BLOOD_MCP_ENABLED') == '1'


@contextmanager
def locked(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / 'mcp-reference.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ReferenceError('照会中です。完了するまでお待ちください。') from None
        try:
            yield directory
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def save(path, state):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
    temporary.replace(path)


def retry_delay(error):
    value = error.headers.get('Retry-After', '') if error.headers else ''
    try:
        return max(3600, int(value))
    except ValueError:
        try:
            return max(3600, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return 3600


def decode_response(raw, mime):
    text = raw.decode('utf-8')
    if mime == 'text/event-stream':
        for event in text.replace('\r\n', '\n').split('\n\n'):
            data = '\n'.join(line[5:].lstrip() for line in event.splitlines() if line.startswith('data:'))
            if data:
                result = json.loads(data)
                if 'result' in result or 'error' in result:
                    return result
        raise ReferenceError('MCPの応答を読み取れませんでした。')
    return json.loads(text)


def check_breeding(directory, sire_name, dam_name):
    if not enabled():
        raise ReferenceError('外部照会は無効です。BLOOD_MCP_ENABLED=1 を設定した場合のみ利用できます。')
    for name in (sire_name, dam_name):
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or any(ord(c) < 32 for c in name):
            raise ReferenceError('公開データにある種牡馬名・繁殖牝馬名をそれぞれ100文字以内で指定してください。')
    arguments = {'sire_name': sire_name.strip(), 'dam_name': dam_name.strip()}
    key = hashlib.sha256(json.dumps(arguments, sort_keys=True).encode()).hexdigest()
    with locked(directory) as directory:
        path = directory / 'mcp-reference-state.json'
        state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        now = time.time()
        cache = state.setdefault('cache', {})
        cached = cache.get(key)
        if cached and 0 <= now - cached['time'] < CACHE_SECONDS:
            return dict(cached['value'], cached=True)
        if state.get('blocked_until', 0) > now:
            raise ReferenceError('エラー後の停止期間中です。外部照会は行いません。')
        if now - state.get('last_lookup', 0) < 60:
            raise ReferenceError('新しい照会は60秒に1回までです。')
        state['last_lookup'] = now
        save(path, state)
        session_headers = {}

        def rpc(method, params, request_id=None):
            timestamps = [t for t in state.get('requests', []) if t > time.time() - 86400]
            now = time.time()
            if len(timestamps) >= 30 or sum(t > now - 3600 for t in timestamps) >= 10:
                raise ReferenceError('自主制限（1時間10回・24時間30回のHTTPリクエスト）に達しました。')
            if timestamps:
                time.sleep(max(0, 3 - (now - timestamps[-1])))
            timestamps.append(time.time())
            state['requests'] = timestamps
            save(path, state)  # Count failed requests too, before connecting.
            payload = {'jsonrpc': '2.0', 'method': method, 'params': params}
            if request_id is not None:
                payload['id'] = request_id
            context = ssl.create_default_context()
            if Path('/etc/ssl/cert.pem').exists():
                context.load_verify_locations('/etc/ssl/cert.pem')
            opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), NoRedirect())
            request = urllib.request.Request(ENDPOINT, json.dumps(payload).encode(),
                {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
                 'User-Agent': 'BloodManager/0.1 (opt-in single-pair reference)', **session_headers})
            with opener.open(request, timeout=15) as response:
                raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise ReferenceError('応答サイズの上限を超えました。')
                session_id = response.headers.get('Mcp-Session-Id')
                if session_id:
                    session_headers['Mcp-Session-Id'] = session_id
                if request_id is None:
                    return None
                result = decode_response(raw, response.headers.get_content_type())
                if not isinstance(result, dict):
                    raise ReferenceError('MCPの応答形式が不正です。')
                if result.get('id') != request_id or 'error' in result or 'result' not in result:
                    raise ReferenceError('MCPがエラーまたは不正な応答を返しました。')
                return result['result']

        try:
            initialized = rpc('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
                'clientInfo': {'name': 'blood-manager', 'version': '0.1'}}, 1)
            if not isinstance(initialized, dict) or initialized.get('protocolVersion') != '2025-03-26':
                raise ReferenceError('対応していないMCPプロトコルです。')
            session_headers['MCP-Protocol-Version'] = initialized['protocolVersion']
            rpc('notifications/initialized', {})
            result = rpc('tools/call', {'name': 'check_breeding', 'arguments': arguments}, 2)
            if not isinstance(result, dict) or result.get('isError'):
                raise ReferenceError('公開馬名を確認してください。MCPがツールエラーを返しました。')
            value = {'source': ENDPOINT, 'checked_at': time.time(), 'arguments': arguments, 'result': result}
            state['cache'] = {k: v for k, v in cache.items() if 0 <= time.time() - v['time'] < CACHE_SECONDS}
            state['cache'][key] = {'time': time.time(), 'value': value}
            save(path, state)
            return dict(value, cached=False)
        except (ReferenceError, urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as error:
            delay = retry_delay(error) if isinstance(error, urllib.error.HTTPError) else 3600
            state['blocked_until'] = time.time() + delay
            save(path, state)
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            if isinstance(error, ReferenceError):
                raise
            raise ReferenceError('外部照会に失敗しました。自動再試行せず、少なくとも1時間停止します。') from None
