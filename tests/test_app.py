import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.request
import urllib.error
import zipfile
import server
from importer import parse_workbook
from breeding import Engine


def horse(hid, name=None, **kwargs):
    return dict(id=hid, name=name or hid, sire_id=None, dam_id=None, sex='不明', birth_year=None,
                status='未設定', notes='', featured=1, version=1, source_name='', factors='', factors_known=1) | kwargs


class ImportTests(unittest.TestCase):
    def test_synthetic_workbook_branching_and_deduplication(self):
        # Fictional pedigree: two managed horses share a sire.
        cells = {'A1': 'Example One', 'B1': 'Shared Sire',
                 'B2': 'Example Dam', 'C2': 'Original Speling',
                 'C3': 'Example Granddam', 'A4': 'Example Two',
                 'B4': 'Shared Sire', 'B5': 'Example Dam'}
        ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
        rows = []
        for row in range(1, 6):
            content = ''.join(f'<c r="{ref}" t="inlineStr"><is><t>{name}</t></is></c>'
                              for ref, name in cells.items() if int(ref[1:]) == row)
            rows.append(f'<row r="{row}">{content}</row>')
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            archive.writestr('xl/worksheets/sheet1.xml',
                             f'<worksheet xmlns="{ns}"><sheetData>{"".join(rows)}</sheetData></worksheet>')
        preview = parse_workbook(output.getvalue())
        self.assertEqual((preview['roots'], preview['cells'], len(preview['horses'])), (2, 8, 6))
        self.assertEqual(preview['conflicts'], [])
        horses = {h['name']: h for h in preview['horses']}
        for name in ('Example One', 'Example Two'):
            self.assertEqual((horses[name]['sire'], horses[name]['dam']),
                             ('Shared Sire', 'Example Dam'))
            self.assertTrue(horses[name]['featured'])
        self.assertEqual(horses['Example Dam']['sex'], '牝')
        self.assertIn('Original Speling', horses)  # Preserve input spelling.

    def test_bad_layout_rejected(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as z:
            z.writestr('xl/worksheets/sheet1.xml', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row><c r="A1" t="inlineStr"><is><t>A</t></is></c><c r="B1" t="inlineStr"><is><t>B</t></is></c></row></sheetData></worksheet>')
        with self.assertRaises(ValueError):
            parse_workbook(output.getvalue())


class GraphTests(unittest.TestCase):
    def test_cycle_rejected(self):
        with self.assertRaisesRegex(ValueError, '循環'):
            server.validate([horse('a', sire_id='b'), horse('b', sire_id='a')])

    def test_same_name_different_id_rejected(self):
        with self.assertRaises(ValueError):
            server.validate([horse('a', '同名'), horse('b', '同名')])

    def test_parent_sex_change_cannot_invalidate_child(self):
        with self.assertRaises(ValueError):
            server.validate([horse('a', sex='牝'), horse('b', sire_id='a')])


class BreedingTests(unittest.TestCase):
    def setUp(self):
        self.data = {'stallion': [], 'broodmare': [], 'ancestor': [], 'nix': [], 'kotta': []}

    def test_missing_data_is_unknown_not_false(self):
        result = Engine([horse('s'), horse('d')], self.data).evaluate('s', 'd')
        for field in ('omoshiro','migoto','kotta','dangerous','nicks'):
            self.assertIsNone(result[field])
        self.assertFalse(result['nitro']['complete'])

    def test_parent_child_detected_even_with_missing_data(self):
        result = Engine([horse('s'), horse('d', sire_id='s')], self.data).evaluate('s', 'd')
        self.assertTrue(result['dangerous'])
        self.assertFalse(result['kotta'])

    def test_same_name_is_not_a_cross(self):
        result = Engine([horse('s','同名'), horse('d','同名')], self.data).evaluate('s','d')
        self.assertEqual(result['crosses'], [])

    def test_system_sets_and_nitro_dedup(self):
        def profile(name, om, mi):
            return {'NAME':name,'ANCESTOR':[name + str(i) for i in range(30)], 'OMOSHIRO':om,'MIGOTO':mi,'SYSTEM_LITTELE':name}
        a, b = profile('S', 'abcd','eefe'), profile('D','effe','abcd')
        a['ANCESTOR'][14] = b['ANCESTOR'][14] = 'Shared'
        self.data.update(stallion=[a],broodmare=[b],ancestor=[{'NAME':'Shared','CROSS':[1,1,1,1,1,0,0,0,0,0,0]}],nix=[{'FATHER':'S','MOTHER':'D','NIX':2}])
        result = Engine([],self.data).evaluate('catalog:S','catalog:D')
        self.assertFalse(result['omoshiro'])
        self.assertTrue(result['migoto'])  # set equality, not multiplicity
        self.assertEqual(result['nicks'],2)
        self.assertEqual([result['nitro'][k] for k in ('speed','stamina','power')],[3,1,1])
        self.assertEqual(result['blood'],6.25)
        self.assertFalse(result['dangerous'])

    def test_homebred_generations_shift_correctly(self):
        s={'NAME':'S','ANCESTOR':['S'+str(i) for i in range(30)],'OMOSHIRO':'abcd','MIGOTO':'efgh','SYSTEM_LITTELE':'S'}
        d={'NAME':'D','ANCESTOR':['D'+str(i) for i in range(30)],'OMOSHIRO':'efgh','MIGOTO':'abcd','SYSTEM_LITTELE':'D'}
        self.data.update(stallion=[s],broodmare=[d])
        engine=Engine([horse('s',source_name='S'),horse('d',source_name='D'),horse('c',sire_id='s',dam_id='d')],self.data)
        p=engine.profile('c')
        self.assertEqual(p['nodes'][2:8],['S','D','S0','S1','D0','D1'])
        self.assertEqual(p['nodes'][16:20],['S6','S7','S8','S9'])
        self.assertEqual(p['om'],'aceg');self.assertEqual(p['mi'],'bdfh')


class APITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_data = server.DATA
        cls.tmp = tempfile.TemporaryDirectory()
        server.DATA = Path(cls.tmp.name)
        server.PASSWORD = 'test-password-only'
        server.initialize()
        cls.http = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True); cls.thread.start()
        cls.url = f'http://127.0.0.1:{cls.http.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown(); cls.http.server_close(); cls.thread.join()
        cls.tmp.cleanup(); server.DATA = cls.old_data

    def request(self, path, body=None, cookie='', custom=True):
        headers = {'Cookie':cookie}
        if body is not None:
            body = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
            if custom: headers['X-Blood-Request'] = '1'
        req = urllib.request.Request(self.url + path, body, headers)
        try:
            with urllib.request.urlopen(req) as r: return r.status,json.load(r),r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code,json.load(e),e.headers

    def test_auth_crud_conflict_and_backup(self):
        self.assertEqual(self.request('/api/horses')[0],401)
        self.assertEqual(self.request('/api/login', {'password':'test-password-only'}, custom=False)[0],403)
        status, _, headers = self.request('/api/login', {'password':'test-password-only'})
        self.assertEqual(status,200); cookie=headers['Set-Cookie'].split(';')[0]
        status,h,_=self.request('/api/horses',horse('ignored') | {'id':''},cookie)
        self.assertEqual(status,200)
        edited=h | {'notes':'PCで編集'}
        self.assertEqual(self.request('/api/horses',edited,cookie)[0],200)
        self.assertEqual(self.request('/api/horses',h | {'notes':'スマホで古い編集'},cookie)[0],409)
        _,backup,_=self.request('/api/backup',cookie=cookie)
        self.assertEqual(backup['horses'][0]['notes'],'PCで編集')
        self.assertEqual(self.request('/api/restore',backup,cookie)[0],400)
        self.assertEqual(self.request('/api/logout',{},cookie)[0],200)
        self.assertEqual(self.request('/api/horses',cookie=cookie)[0],401)

    def test_mcp_endpoint_is_opt_in_and_only_accepts_explicit_names(self):
        _, _, headers = self.request('/api/login', {'password': 'test-password-only'})
        cookie = headers['Set-Cookie'].split(';')[0]
        with patch.dict('os.environ', {'BLOOD_MCP_ENABLED': '0'}):
            # API requests are loopback; the module's enabled gate precedes network setup.
            self.assertEqual(self.request('/api/mcp/check-breeding',
                {'sire_name': 'S', 'dam_name': 'D'}, cookie)[0], 400)
        with patch.object(server.mcp_reference, 'check_breeding') as lookup:
            self.assertEqual(self.request('/api/mcp/check-breeding',
                {'sire_name': 'S', 'dam_name': 'D', 'notes': 'private'}, cookie)[0], 400)
            lookup.assert_not_called()
            lookup.return_value = {'cached': True, 'result': {'content': []}}
            status, result, _ = self.request('/api/mcp/check-breeding',
                {'sire_name': 'Public Sire', 'dam_name': 'Public Dam'}, cookie)
            self.assertEqual(status, 200)
            self.assertTrue(result['cached'])
            lookup.assert_called_once_with(server.DATA, 'Public Sire', 'Public Dam')

    def test_external_catalog_refresh_is_removed(self):
        _, _, headers = self.request('/api/login', {'password': 'test-password-only'})
        cookie = headers['Set-Cookie'].split(';')[0]
        status, result, _ = self.request('/api/catalog/refresh', {}, cookie)
        self.assertEqual(status, 410)
        self.assertIn('公開版', result['error'])

    def test_route_search_is_local_and_bounded(self):
        def profile(name, om, mi):
            return {'NAME': name, 'ANCESTOR': [name + str(i) for i in range(30)],
                    'OMOSHIRO': om, 'MIGOTO': mi, 'SYSTEM_LITTELE': name}

        data = {'stallion': [profile('S1', 'jkel', 'aaaa'),
                             profile('S2', 'cmin', 'aaaa'),
                             profile('S3', 'defg', 'cija')],
                'broodmare': [profile('D', 'abcd', 'aaaa')],
                'ancestor': [], 'kotta': [], 'nix': []}
        # More than 5,000 unhelpful intermediate combinations precede S1→S2.
        # A score-based beam used to discard the only useful lineage.
        data['stallion'] = [profile(f'Decoy{i}', 'aaaa', 'aaaa') for i in range(72)] + data['stallion']
        rows = [horse('dam', sex='牝', source_name='D')]
        rows += [horse(name, sex='牡', status='種牡馬', source_name=name)
                 for name in (s['NAME'] for s in data['stallion'])]
        snapshot = {'data': data, 'source': 'test fixture', 'fetched_at': 'test'}
        _, _, headers = self.request('/api/login', {'password': 'test-password-only'})
        cookie = headers['Set-Cookie'].split(';')[0]
        with patch.object(server, 'read_horses', return_value=rows), \
                patch.object(server.catalog, 'load', return_value=snapshot):
            for scope in ('all', 'registered'):
                with self.subTest(scope=scope):
                    status, result, _ = self.request('/api/breeding/routes',
                        {'dam_id': 'dam', 'depth': 3, 'condition': 'perfect', 'scope': scope}, cookie)
                    self.assertEqual(status, 200)
                    route = next(r for r in result['routes'] if r['names'] == ['S1', 'S2', 'S3'])
                    self.assertTrue(route['result']['omoshiro'])
                    self.assertTrue(route['result']['migoto'])
                    self.assertFalse(route['result']['dangerous'])
                    self.assertTrue(route['result']['pedigree_complete'])
                    self.assertEqual(route['result']['missing'], [])
                    self.assertLessEqual(len(result['routes']), result['limit'])


if __name__ == '__main__':
    unittest.main()
