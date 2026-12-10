from contextlib import closing

from rackcache import app
from support import StoreTest


class TestBundles(StoreTest):
    def test_manifest_ids_stable_across_page_order(self):
        pages = {'2': '0000000000000000', '0': '0102030405060708'}
        first = self.manufacture(bundle='first', pages=pages)
        second = self.manufacture(bundle='second', pages=dict(reversed(list(pages.items()))))
        self.assertEqual(first['digest'], second['digest'])

    def test_manifest_id_depends_on_mode_and_model(self):
        first = self.manufacture()
        overlay = self.manufacture(mode='overlay', bundle='delta')
        another = self.manufacture(model='swift', bundle='other')
        self.assertEqual(len({first['digest'], overlay['digest'], another['digest']}), 3)

    def test_duplicate_name_requires_identical_content(self):
        self.assertEqual(self.manufacture(), self.manufacture())
        with self.assertRaisesRegex(ValueError, 'bound to different content'):
            self.manufacture(mode='overlay')

    def test_capture_manifest_binds_original_ranges(self):
        self.tape('day', [(4, '0909090909090909')])
        capture = self.command('capture', tape='day', capture='day-seal')
        bundle = self.command('pack', bundle='dispatch', capture='day-seal', mode='image')
        self.assertEqual(bundle['source']['ranges'], {'4': [[4, 25]]})
        self.assertEqual(bundle['source']['digest'], capture['digest'])
        self.assertEqual(bundle['model'], 'sparrow')

    def test_transfer_between_databases_verifies_digest(self):
        original = self.manufacture(mode='overlay')
        transfer = self.command('bundle-out', bundle='dispatch')
        with closing(app.connect(':memory:')) as target:
            imported = app.call(target, 'bundle-in', transfer)
            self.assertEqual(imported, original)
            transfer['payload'] = transfer['payload'].replace('sparrow', 'osprey')
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                app.call(target, 'bundle-in', transfer)

    def test_invalid_layout_is_rejected_before_persistence(self):
        for pages in ({'3': '01'}, {'16': 'aabbccddeeff0011'}, {'03': 'aabbccddeeff0011'}):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                self.manufacture(pages=pages)
        with self.assertRaisesRegex(ValueError, 'unknown bundle'):
            self.command('bundle', bundle='dispatch')

    def test_transfer_rejects_valid_hash_with_inconsistent_origin(self):
        import hashlib
        import json

        self.tape('day', [(0, '0102030405060708')])
        self.command('capture', tape='day', capture='seal')
        self.command('pack', bundle='dispatch', capture='seal', mode='image')
        transfer = self.command('bundle-out', bundle='dispatch')
        data = json.loads(transfer['payload'])
        data['source']['ranges'] = {'1': [[4, 25]]}
        encoded = json.dumps(data, sort_keys=True, separators=(',', ':'))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            self.command('bundle-in', bundle='faulty', payload=encoded, digest=digest)
        self.assertEqual(self.command('bundle', bundle='dispatch')['source']['ranges'], {'0': [[4, 25]]})

    def test_capture_pack_cannot_take_operator_page_overrides(self):
        self.tape('day', [(0, '0102030405060708')])
        self.command('capture', tape='day', capture='seal')
        with self.assertRaisesRegex(ValueError, 'takes model and pages'):
            self.command('pack', bundle='override', mode='image', capture='seal',
                         pages={'0': 'ffffffffffffffff'})
        with self.assertRaisesRegex(ValueError, 'takes model and pages'):
            self.command('pack', bundle='override', mode='image', capture='seal', model='swift')
        with self.assertRaisesRegex(ValueError, 'unknown bundle'):
            self.command('bundle', bundle='override')
        record = self.command('pack', bundle='verified', mode='image', capture='seal')
        self.assertEqual(record['model'], 'sparrow')
        self.assertEqual(record['pages'], {'0': '0102030405060708'})
