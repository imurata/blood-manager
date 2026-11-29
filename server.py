"""Private, single-owner pedigree manager. Python 3.11+, no dependencies."""
import csv
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
import zipfile
from contextlib import contextmanager
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
from importer import parse_workbook
import catalog
import mcp_reference
from breeding import Engine, FACTORS

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get('BLOOD_DATA_DIR', ROOT / '.data'))
SESSIONS = {}
ATTEMPTS = {}
PASSWORD = ''
FIELDS = ('id', 'name', 'sire_id', 'dam_id', 'sex', 'birth_year', 'status', 'notes', 'featured', 'version', 'source_name', 'factors', 'factors_known')
STATUSES = ('未設定', '現役', '繁殖', '種牡馬', '引退', '祖先')


@contextmanager
def connection():
    db = sqlite3.connect(DATA / 'horses.sqlite3', timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    with connection() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS horses (
            id TEXT PRIMARY KEY, name TEXT NOT NULL,
            sire_id TEXT REFERENCES horses(id), dam_id TEXT REFERENCES horses(id),
            sex TEXT NOT NULL DEFAULT '不明', birth_year INTEGER,
            status TEXT NOT NULL DEFAULT '未設定', notes TEXT NOT NULL DEFAULT '',
            featured INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1)''')
        columns = {row[1] for row in db.execute('PRAGMA table_info(horses)')}
        for name, definition in [('source_name', "TEXT NOT NULL DEFAULT ''"), ('factors', "TEXT NOT NULL DEFAULT ''"), ('factors_known', 'INTEGER NOT NULL DEFAULT 0')]:
            if name not in columns:
                db.execute(f'ALTER TABLE horses ADD COLUMN {name} {definition}')


def read_horses():
    with connection() as db:
        return [dict(r) for r in db.execute('SELECT * FROM horses ORDER BY name')]


def validate(records):
    ids = {h['id']: h for h in records}
    if len(ids) != len(records):
        raise ValueError('馬IDが重複しています。')
    names = [h['name'].strip() for h in records]
    if len(names) != len(set(names)):
        raise ValueError('同じ馬名は登録できません。既存の馬を編集してください。')
    for h in records:
        if not isinstance(h['id'], str) or not h['id'] or h['id'].startswith(('local:', 'catalog:')):
            raise ValueError('馬IDが不正です。')
        if not isinstance(h['name'], str) or not h['name'].strip() or len(h['name']) > 100:
            raise ValueError('馬名は1〜100文字で入力してください。')
        if h['sex'] not in ('牡', '牝', '騸', '不明') or h['status'] not in STATUSES:
            raise ValueError('性別または状態が不正です。')
        if h['status'] == '種牡馬' and h['sex'] != '牡':
            raise ValueError('種牡馬は性別を牡にしてください。')
        factors = [f for f in h.get('factors', '').split(',') if f]
        if len(factors) > 2 or any(f not in FACTORS for f in factors) or len(set(factors)) != len(factors):
            raise ValueError('因子は異なる2つまで選択してください。')
        if h.get('source_name') and (h['sire_id'] or h['dam_id']):
            raise ValueError('既存馬データの参照と、自家生産馬の父母指定は併用できません。')
        if h['birth_year'] is not None and (type(h['birth_year']) is not int or not 0 <= h['birth_year'] <= 99999):
            raise ValueError('生年は0〜99999の整数で入力してください。')
        if not isinstance(h['notes'], str) or len(h['notes']) > 10000:
            raise ValueError('メモは10000文字以内で入力してください。')
        for key, allowed in [('sire_id', ('牡', '不明')), ('dam_id', ('牝', '不明'))]:
            if h[key] and (h[key] not in ids or ids[h[key]]['sex'] not in allowed):
                raise ValueError('父母のIDまたは性別が不正です。')
        if h['sire_id'] and h['sire_id'] == h['dam_id']:
            raise ValueError('父と母に同じ馬は指定できません。')
    done, active = set(), set()
    def visit(hid):
        if hid in active:
            raise ValueError('親子関係が循環しています。父母を確認してください。')
        if not hid or hid in done:
            return
        active.add(hid)
        visit(ids[hid]['sire_id'])
        visit(ids[hid]['dam_id'])
        active.remove(hid)
        done.add(hid)
    for hid in ids:
        visit(hid)


def insert(db, h):
    db.execute('INSERT INTO horses (' + ','.join(FIELDS) + ') VALUES (' + ','.join('?' for _ in FIELDS) + ')', tuple(h[f] for f in FIELDS))


def import_records(preview):
    if preview['conflicts']:
        raise ValueError('同名馬の父母に矛盾があります。取り込みを中止しました。')
    ids = {h['name']: secrets.token_hex(12) for h in preview['horses']}
    snapshot = catalog.load(DATA)
    names = {h['NAME'] for key in ('stallion', 'broodmare') for h in snapshot['data'][key]} if snapshot else set()
    records = [dict(id=ids[h['name']], name=h['name'], sire_id=ids.get(h['sire']), dam_id=ids.get(h['dam']),
                    sex=h['sex'], birth_year=None, status='未設定' if h['featured'] else '祖先',
                    notes='', featured=int(h['featured']), version=1,
                    source_name=h['name'] if not h['sire'] and not h['dam'] and h['name'] in names else '',
                    factors='', factors_known=0) for h in preview['horses']]
    validate(records)
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT COUNT(*) FROM horses').fetchone()[0]:
            raise ValueError('Excel取り込みは空のデータベースでのみ実行できます。')
        db.execute('PRAGMA defer_foreign_keys=ON')
        for h in records:
            insert(db, h)
    return len(records)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, value, mime='application/json; charset=utf-8', headers=None):
        body = json.dumps(value, ensure_ascii=False).encode() if mime.startswith('application/json') else value
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for key, val in (headers or {}).items():
            self.send_header(key, val)
        self.end_headers()
        self.wfile.write(body)

    def authenticated(self):
        if not PASSWORD:
            return True
        cookie = SimpleCookie()
        cookie.load(self.headers.get('Cookie', ''))
        token = cookie.get('session')
        return token and SESSIONS.get(token.value, 0) > time.time()

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith('/api/'):
            if not self.authenticated():
                return self.send(401, {'error': 'ログインしてください。'})
            if path == '/api/horses':
                return self.send(200, read_horses())
            if path == '/api/catalog':
                snapshot = catalog.load(DATA)
                if not snapshot:
                    return self.send(200, {'available': False, 'horses': [], 'source': 'local', 'mcp_enabled': mcp_reference.enabled()})
                factor_map = {a['NAME']: [f for f, value in zip(FACTORS, a.get('CROSS', [])) if value] for a in snapshot['data']['ancestor']}
                return self.send(200, {'available': True, 'mcp_enabled': mcp_reference.enabled(), 'source': snapshot['source'], 'fetched_at': snapshot['fetched_at'],
                    'horses': [dict(name=h['NAME'], kind=kind, price=h.get('PRICE'), small=h.get('SYSTEM_LITTELE'),
                                    big=h.get('SYSTEM_BIG'), factors=sorted({factor for ancestor in h.get('ANCESTOR', []) for factor in factor_map.get(ancestor, [])})) for kind in ('stallion', 'broodmare') for h in snapshot['data'][kind]]})
            if path == '/api/backup':
                return self.send(200, {'format': 'blood-manager', 'version': 1, 'horses': read_horses()}, headers={'Content-Disposition': 'attachment; filename="blood-manager.json"'})
            if path == '/api/csv':
                out = io.StringIO(); writer = csv.DictWriter(out, fieldnames=FIELDS); writer.writeheader()
                for h in read_horses():
                    writer.writerow({k: ("'" + v if isinstance(v, str) and v.startswith(('=', '+', '-', '@')) else v) for k, v in h.items()})
                return self.send(200, ('\ufeff' + out.getvalue()).encode(), 'text/csv; charset=utf-8', {'Content-Disposition': 'attachment; filename="horses.csv"'})
            return self.send(404, {'error': '見つかりません。'})
        files = {'/': 'index.html', '/app.js': 'app.js', '/breeding-ui.js': 'breeding-ui.js', '/style.css': 'style.css', '/manifest.webmanifest': 'manifest.webmanifest', '/icon.svg': 'icon.svg'}
        if path not in files:
            return self.send(404, {'error': '見つかりません。'})
        types = {'html': 'text/html; charset=utf-8', 'js': 'text/javascript; charset=utf-8', 'css': 'text/css; charset=utf-8', 'webmanifest': 'application/manifest+json', 'svg': 'image/svg+xml'}
        return self.send(200, (ROOT / 'static' / files[path]).read_bytes(), types[files[path].split('.')[-1]])

    def do_POST(self):
        try:
            # A non-simple custom header prevents cross-origin form writes, including login CSRF.
            if self.headers.get('X-Blood-Request') != '1':
                return self.send(403, {'error': '無効なリクエストです。'})
            length = int(self.headers.get('Content-Length', 0))
            if not 0 < length <= 5_000_000:
                return self.send(413, {'error': 'ファイルは5MB以下にしてください。'})
            body = self.rfile.read(length)
            path = urlparse(self.path).path
            if path == '/api/login':
                address = self.client_address[0]
                attempts = [t for t in ATTEMPTS.get(address, []) if t > time.time() - 300]
                ATTEMPTS[address] = attempts
                if len(attempts) >= 10:
                    return self.send(429, {'error': '試行回数が多すぎます。5分後に再試行してください。'})
                value = json.loads(body).get('password', '')
                if not isinstance(value, str) or not hmac.compare_digest(hashlib.sha256(value.encode()).digest(), hashlib.sha256(PASSWORD.encode()).digest()):
                    attempts.append(time.time())
                    return self.send(401, {'error': 'パスワードが違います。'})
                token = secrets.token_urlsafe(32); SESSIONS[token] = time.time() + 86400 * 7
                secure = '; Secure' if os.environ.get('BLOOD_SECURE_COOKIE') == '1' else ''
                return self.send(200, {'ok': True}, headers={'Set-Cookie': f'session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800{secure}'})
            if not self.authenticated():
                return self.send(401, {'error': 'ログインしてください。'})
            if path == '/api/logout':
                cookie = SimpleCookie(self.headers.get('Cookie', ''))
                if cookie.get('session'):
                    SESSIONS.pop(cookie['session'].value, None)
                return self.send(200, {'ok': True}, headers={'Set-Cookie': 'session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
            if path in ('/api/import/preview', '/api/import/commit'):
                preview = parse_workbook(body)
                return self.send(200, preview if path.endswith('preview') else {'count': import_records(preview)})
            payload = json.loads(body)
            if path == '/api/mcp/check-breeding':
                if not isinstance(payload, dict) or set(payload) != {'sire_name', 'dam_name'}:
                    raise ValueError('送信できるのは公開馬名2頭のみです。')
                return self.send(200, mcp_reference.check_breeding(DATA, payload['sire_name'], payload['dam_name']))
            if path == '/api/catalog/refresh':
                return self.send(410, {'error': '公開版では外部データの取得・更新機能を提供していません。'})
            if path == '/api/pedigree':
                snapshot = catalog.load(DATA)
                records = read_horses()
                if payload.get('id') not in {h['id'] for h in records}:
                    raise ValueError('対象の馬が見つかりません。')
                empty = {key: [] for key in ('stallion','broodmare','ancestor','kotta','nix')}
                engine = Engine(records, snapshot['data'] if snapshot else empty)
                return self.send(200, engine.pedigree_tree(payload['id']))
            if path == '/api/breeding':
                snapshot = catalog.load(DATA)
                if not snapshot:
                    raise ValueError('配合用のローカルデータがありません。公開版には参照データと取得機能を同梱していません。')
                records = read_horses()
                dam = next((h for h in records if h['id'] == payload.get('dam_id')), None)
                if not dam or dam['sex'] not in ('牝', '不明'):
                    raise ValueError('繁殖牝馬を選択してください。')
                if payload.get('long_weight', 1) not in (1, 2):
                    raise ValueError('長距離因子の重みが不正です。')
                engine = Engine(records, snapshot['data'])
                if payload.get('scope') == 'registered':
                    sires = [h['id'] for h in records if h['status'] == '種牡馬' and h['sex'] == '牡']
                else:
                    sires = ['catalog:' + h['NAME'] for h in snapshot['data']['stallion']]
                    sires += [h['id'] for h in records if h['status'] == '種牡馬' and not h['source_name']]
                results = []
                for sire_id in sires:
                    result = engine.evaluate(sire_id, dam['id'], payload.get('long_weight', 1))
                    result['homebred'] = not sire_id.startswith('catalog:') and not next((h for h in records if h['id'] == sire_id), {}).get('source_name', '')
                    results.append(result)
                return self.send(200, {'results': results,
                                       'source': snapshot['source'], 'fetched_at': snapshot['fetched_at']})
            if path == '/api/breeding/routes':
                snapshot = catalog.load(DATA)
                if not snapshot:
                    raise ValueError('配合用のローカルデータがありません。公開版には参照データと取得機能を同梱していません。')
                records = read_horses(); dam = next((h for h in records if h['id'] == payload.get('dam_id')), None)
                depth = payload.get('depth', 3)
                if not dam or not isinstance(depth, int) or depth not in (2, 3):
                    raise ValueError('繁殖牝馬と世代数を確認してください。')
                candidates = ['catalog:' + h['NAME'] for h in snapshot['data']['stallion']]
                if payload.get('scope') == 'registered':
                    candidates = [h['id'] for h in records if h['status'] == '種牡馬' and h['sex'] == '牡']
                base = list(records); beam = [{'dam_id': dam['id'], 'names': [], 'score': 0}]
                engine = Engine(base, snapshot['data'])
                evaluation_cache = {}
                evaluations = 0
                beam_limit = 5000
                route_results = []
                final_candidates = {}

                def finishing_sires(dam_om):
                    if dam_om not in final_candidates:
                        final_candidates[dam_om] = [s for s in candidates
                            if len(dam_om) == 4 and all('a' <= x <= 'o' for x in dam_om)
                            and len(engine.profile(s)['om']) == 4
                            and all('a' <= x <= 'o' for x in engine.profile(s)['om'])
                            and set(engine.profile(s)['mi']) == set(dam_om)
                            and len(set(engine.profile(s)['om'] + dam_om)) >= 7]
                    return final_candidates[dam_om]

                for generation in range(depth):
                    next_beam = []
                    for route in beam:
                        dam_profile = engine.profile(route['dam_id'])
                        eligible = finishing_sires(dam_profile['om']) if generation == depth - 1 else candidates
                        for sire_id in eligible:
                            # 最終世代は、系統コードだけで面白/見事の必要条件を判定できる。
                            # 条件を満たし得ない種牡馬は重い血統展開を行わない。
                            if generation == depth - 2:
                                # 次の牝仔に完璧を成立させられる種牡馬がいる経路だけ展開する。
                                # 中間配合の点数では、将来成立する経路を判別できない。
                                sire_profile = engine.profile(sire_id)
                                f, m = sire_profile['om'], dam_profile['om']
                                f0 = 'f' if sire_profile.get('name') == 'オグリキャップ' else f[0]
                                m0 = 'f' if dam_profile.get('name') == 'オグリキャップ' else m[0]
                                if not finishing_sires(f0 + f[2] + m0 + m[2]):
                                    continue
                            cache_key = (sire_id, route['dam_id'])
                            result = evaluation_cache.get(cache_key)
                            if result is None:
                                result = engine.evaluate(sire_id, route['dam_id'], 1)
                                evaluation_cache[cache_key] = result
                                evaluations += 1
                            # 危険な配合は次代の母体として使わない。
                            # 判定不可(None)は情報不足なので残し、誤除外しない。
                            if result['dangerous'] is True:
                                continue
                            score = int(bool(result['omoshiro'])) + int(bool(result['migoto'])) + int(bool(result['kotta'])) + (result['nicks'] or 0) * .1
                            if generation == depth - 1:
                                wanted = payload.get('condition', 'perfect')
                                qualifies = result['omoshiro'] is True and result['migoto'] is True and (wanted == 'perfect' or result['kotta'] is True)
                                if qualifies:
                                    route_results.append({'names': route['names'] + [result['sire_name']], 'result': result})
                            else:
                                child_id = f'route-{generation}-{len(next_beam)}-{len(route["names"])}'
                                # 仮想馬はDBへ保存しない。Engineが解決できるカタログIDも保持する。
                                base.append(dict(id=child_id, name=f'仮想仔{child_id}', sire_id=sire_id,
                                                 dam_id=route['dam_id'], sex='牝', birth_year=None, status='繁殖', notes='', featured=0, version=1,
                                                 source_name='', factors='', factors_known=0))
                                engine.horses[child_id] = base[-1]
                                next_beam.append({'dam_id': child_id, 'names': route['names'] + [result['sire_name']], 'score': score})
                    # 同じ中間血統状態は1つにまとめる。状態が同じなら短い/高得点の経路を残す。
                    unique = {}
                    for candidate in next_beam:
                        signature = (candidate['dam_id'], tuple(candidate['names']))
                        previous = unique.get(signature)
                        if previous is None or candidate['score'] > previous['score']:
                            unique[signature] = candidate
                    next_beam = list(unique.values())
                    next_beam.sort(key=lambda r: r['score'], reverse=True)
                    # 5,000件は表示上限のみ。途中候補を切ると成立ルートを失う。
                    beam = next_beam
                route_results.sort(key=lambda r: (-int(r['result']['omoshiro']), -int(r['result']['migoto']), r['names']))
                return self.send(200, {'routes': route_results[:beam_limit], 'limit': beam_limit, 'evaluations': evaluations,
                                       'pruned_dangerous': True, 'source': snapshot['source'], 'fetched_at': snapshot['fetched_at']})
            if path == '/api/restore':
                if payload.get('format') != 'blood-manager' or payload.get('version') != 1:
                    raise ValueError('対応していないバックアップ形式です。')
                records = [{f: h.get(f, 0 if f == 'factors_known' else '') if f in ('source_name','factors','factors_known') else h[f] for f in FIELDS} for h in payload['horses']]
                validate(records)
                with connection() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if db.execute('SELECT COUNT(*) FROM horses').fetchone()[0]:
                        raise ValueError('復元先は空のデータベースにしてください。既存データは上書きしません。')
                    db.execute('PRAGMA defer_foreign_keys=ON')
                    for h in records:
                        insert(db, h)
                return self.send(200, {'count': len(records)})
            if path == '/api/horses':
                hid = payload.get('id') or secrets.token_hex(12)
                with connection() as db:
                    db.execute('BEGIN IMMEDIATE')
                    existing = db.execute('SELECT * FROM horses WHERE id=?', (hid,)).fetchone()
                    if payload.get('id') and not existing:
                        raise ValueError('対象の馬が見つかりません。')
                    if existing and payload.get('version') != existing['version']:
                        return self.send(409, {'error': '別の端末で更新されています。一覧を再読み込みしてから編集してください。'})
                    h = dict(id=hid, name=payload['name'].strip(), sire_id=payload.get('sire_id') or None,
                             dam_id=payload.get('dam_id') or None, sex=payload.get('sex', '不明'), birth_year=payload.get('birth_year'),
                             status=payload.get('status', '未設定'), notes=payload.get('notes', ''),
                             featured=int(bool(payload.get('featured', True))), version=existing['version'] + 1 if existing else 1,
                             source_name=payload.get('source_name', ''), factors=payload.get('factors', ''), factors_known=int(bool(payload.get('factors_known'))))
                    if h['source_name']:
                        snapshot = catalog.load(DATA)
                        matches = [m for kind in ('stallion','broodmare') for m in snapshot['data'][kind] if m['NAME'] == h['source_name']] if snapshot else []
                        if not matches:
                            raise ValueError('参照する既存馬が見つかりません。')
                    others = [dict(r) for r in db.execute('SELECT * FROM horses WHERE id != ?', (hid,))]
                    validate(others + [h])
                    if existing:
                        db.execute('UPDATE horses SET ' + ','.join(f + '=?' for f in FIELDS[1:]) + ' WHERE id=?', tuple(h[f] for f in FIELDS[1:]) + (hid,))
                    else:
                        insert(db, h)
                return self.send(200, h)
            if path == '/api/horses/bulk-status':
                updates = payload.get('updates', [])
                if not isinstance(updates, list) or len(updates) > 500:
                    raise ValueError('一括更新の形式または件数が不正です。')
                allowed = set(STATUSES)
                with connection() as db:
                    db.execute('BEGIN IMMEDIATE')
                    for item in updates:
                        hid, status = item.get('id'), item.get('status')
                        if not hid or status not in allowed:
                            raise ValueError('対象の馬または状態が不正です。')
                        row = db.execute('SELECT version FROM horses WHERE id=?', (hid,)).fetchone()
                        if not row:
                            raise ValueError('対象の馬が見つかりません。')
                        if item.get('version') is not None and int(item['version']) != row['version']:
                            return self.send(409, {'error': '別の端末で更新されています。一覧を再読み込みしてください。'})
                        db.execute('UPDATE horses SET status=?, version=version+1 WHERE id=?', (status, hid))
                return self.send(200, {'count': len(updates)})
            return self.send(404, {'error': '見つかりません。'})
        except (ValueError, KeyError, TypeError, RecursionError, sqlite3.IntegrityError, zipfile.BadZipFile) as error:
            return self.send(400, {'error': str(error) if isinstance(error, ValueError) else '入力形式を確認してください。'})


if __name__ == '__main__':
    import zipfile
    initialize()
    PASSWORD = os.environ.get('BLOOD_PASSWORD', '')
    host, port = os.environ.get('BLOOD_HOST', '127.0.0.1'), int(os.environ.get('PORT', '8765'))
    print(f'Blood Manager: http://{host}:{port}', flush=True)
    print('認証: パスワードなし（BLOOD_PASSWORD を設定した場合のみ有効）', flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()
