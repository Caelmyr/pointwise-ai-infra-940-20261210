import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from rackcache import app, diagnostics
from rackcache.http import RackHTTPServer
from support import external


class TestIntegration(unittest.TestCase):
    def test_demo_issues_real_delivery_and_reopens_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'demo.db'
            demo = diagnostics.principal_demo(db, 7)
            self.assertEqual(demo['probe']['combined_score'], 36)
            self.assertEqual(demo['tape']['chunks'], 8)
            receipt = external(db, 'receipt', ticket=demo['receipt']['ticket'])
            self.assertEqual(receipt, demo['receipt'])
            self.assertTrue(external(db, 'check-install', ticket=receipt['ticket'])['intact'])

    def test_json_arguments_reject_duplicate_keys(self):
        with self.assertRaisesRegex(ValueError, 'duplicate JSON field'):
            app.load_arguments('{"pages":{"0":"first","0":"second"}}')

    def test_real_http_api_uses_persistent_business_state(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'http.db'
            with RackHTTPServer(('127.0.0.1', 0), db) as server:
                worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.005})
                worker.start()
                try:
                    base = f'http://127.0.0.1:{server.server_address[1]}'

                    def call(path, body=None):
                        data = None if body is None else json.dumps(body).encode()
                        with urlopen(Request(base + path, data=data), timeout=2) as response:
                            return json.load(response)

                    self.assertEqual(call('/healthz')['status'], 'ok')
                    self.assertIn('/api/install', call('/routes')['post'])
                    call('/api/node', {'node': 'http', 'model': 'sparrow', 'profile': 'legacy'})
                    call('/api/pack', {'bundle': 'load', 'model': 'sparrow', 'mode': 'image',
                                       'pages': {'2': '0000000000000000'}})
                    call('/api/install', {'ticket': 'ticket', 'bundle': 'load', 'node': 'http'})
                    result = call('/api/probe', {'job': 'proof', 'node': 'http', 'slots': [2, 4]})
                    self.assertEqual([item['hit'] for item in result['reads']], [True, False])
                    self.assertEqual(external(db, 'probe-view', job='proof'), result)
                finally:
                    server.shutdown()
                    worker.join(timeout=2)

    def test_export_cross_database_install_and_probe(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'origin.db'
            target = Path(folder) / 'target.db'
            demo = diagnostics.principal_demo(source, 8)
            artifact = external(source, 'bundle-out', bundle=demo['bundle']['bundle'])
            imported = external(target, 'bundle-in', **artifact)
            external(target, 'node', node='target', model='sparrow', profile='legacy',
                     pages={'1': 'aabbccddeeff0011'})
            receipt = external(target, 'install', node='target', ticket='dry-run', bundle=artifact['bundle'])
            probe = external(target, 'probe', job='inspect', node='target', slots=[0, 1, 2])
            self.assertEqual(receipt['removed'], [1])
            self.assertEqual(receipt['digest'], imported['digest'])
            self.assertEqual(probe['reads'][0]['score'], 36)
            self.assertFalse(probe['reads'][1]['hit'])
            self.assertTrue(probe['reads'][2]['hit'])
            self.assertEqual(external(target, 'receipt', ticket='dry-run'), receipt)

    def test_concurrent_exact_retries_commit_a_single_fragment(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'race.db'
            external(path, 'open', tape='shared', model='sparrow')
            payload = b'KP1\nP 2 0000000000000000\nZ 1\n'
            starting = threading.Barrier(2)

            def submit():
                starting.wait(timeout=2)
                return external(path, 'append', tape='shared', offset=0, block=payload)

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(submit) for _ in range(2)]
                records = [future.result(timeout=3) for future in futures]
            self.assertEqual(sorted(row['retried'] for row in records), [False, True])
            state = external(path, 'upload-status', tape='shared')
            self.assertEqual((state['offset'], state['chunks'], state['record_count']), (len(payload), 1, 1))
            self.assertEqual(external(path, 'capture', tape='shared', capture='seal')['pages'],
                             {'2': '0000000000000000'})

    def test_concurrent_install_retries_write_one_revision(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'install.db'
            external(db, 'node', node='target', model='sparrow', profile='modern',
                     pages={'1': 'aabbccddeeff0011'})
            external(db, 'pack', bundle='dispatch', mode='overlay', model='sparrow',
                     pages={'2': '0000000000000000'})
            starting = threading.Barrier(2)

            def install():
                starting.wait(timeout=2)
                return external(db, 'install', ticket='same', bundle='dispatch', node='target')

            with ThreadPoolExecutor(max_workers=2) as pool:
                first, second = [pool.submit(install) for _ in range(2)]
                receipts = (first.result(timeout=3), second.result(timeout=3))
            self.assertEqual(receipts[0], receipts[1])
            inventory = external(db, 'resident', node='target')
            self.assertEqual(inventory['revision'], 1)
            self.assertEqual(inventory['pages'], {'1': 'aabbccddeeff0011', '2': '0000000000000000'})
            moves = external(db, 'node-history', node='target')['changes']
            self.assertEqual([row['action'] for row in moves], ['register', 'install'])
            self.assertEqual(external(db, 'installs', node='target')['receipts'], [receipts[0]])
