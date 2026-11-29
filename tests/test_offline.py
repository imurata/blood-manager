"""Regression checks for the public build's removal of outbound access."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import catalog
from breeding import Engine


class OfflineTests(unittest.TestCase):
    def test_catalog_and_engine_work_with_network_connections_blocked(self):
        with tempfile.TemporaryDirectory() as tmp, patch('socket.socket.connect', side_effect=AssertionError('Network forbidden')):
            self.assertIsNone(catalog.load(tmp))
            snapshot = {'source': 'https://example.invalid/never-fetch',
                        'fetched_at': '2026-01-01T00:00:00+00:00',
                        'data': {key: [] for key in ('stallion', 'broodmare', 'ancestor', 'kotta', 'nix')}}
            (Path(tmp) / 'catalog.json').write_text(json.dumps(snapshot))
            self.assertEqual(catalog.load(tmp), snapshot)
            horses = [dict(id=hid, name=hid, sire_id=None, dam_id=None, source_name='')
                      for hid in ('sire', 'dam')]
            Engine(horses, snapshot['data']).evaluate('sire', 'dam')
            self.assertFalse(hasattr(catalog, 'refresh'))

    def test_ui_has_no_external_urls_or_refresh_control(self):
        root = Path(__file__).resolve().parents[1]
        for name in ('index.html', 'app.js', 'breeding-ui.js', 'style.css', 'manifest.webmanifest'):
            text = (root / 'static' / name).read_text()
            self.assertNotRegex(text, r'https?://|(?i:ds2\.yublog\.com)')
            self.assertNotIn('catalog-refresh', text)
