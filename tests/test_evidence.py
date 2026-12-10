from support import StoreTest


class TestEvidence(StoreTest):
    def capture(self, tape='day', name='seal'):
        return self.command('capture', tape=tape, capture=name)

    def test_identical_duplicates_preserve_provenance(self):
        self.tape('day', [(1, '0102030405060708')] * 2)
        record = self.capture()
        self.assertEqual(record['pages'], {'1': '0102030405060708'})
        self.assertEqual(record['findings'][0]['ranges'], [[4, 25], [25, 46]])
        self.assertEqual(record['count'], 2)

    def test_differing_duplicates_taint_only_that_slot(self):
        self.tape('day', [(1, '0102030405060708'), (1, '0102030405060709'), (0, 'aabbccddeeff0011')])
        record = self.capture()
        self.assertEqual(record['pages'], {'0': 'aabbccddeeff0011'})
        self.assertEqual(record['summary'], {'adopted': 1, 'conflicts': 1, 'slot_count': 2})
        self.assertIsNone(record['findings'][1]['value'])

    def test_capture_requires_committed_seal(self):
        self.command('open', tape='day', model='sparrow')
        self.command('append', tape='day', offset=0, block=b'KP1\nP 0 0000000000000000\nZ 1')
        with self.assertRaisesRegex(ValueError, 'missing its seal'):
            self.capture()
        with self.assertRaisesRegex(ValueError, 'unknown capture'):
            self.command('capture-view', capture='seal')

    def test_zero_and_absent_are_distinguishable(self):
        self.tape('day', [(2, '0000000000000000')])
        self.capture()
        zero = self.command('page-evidence', capture='seal', slot=2)
        absent = self.command('page-evidence', capture='seal', slot=3)
        self.assertEqual((zero['status'], zero['value']), ('adopted', '0000000000000000'))
        self.assertEqual((absent['status'], absent['ranges']), ('absent', []))

    def test_empty_seal_has_no_dispatch_pages(self):
        self.tape('day', [])
        self.assertEqual(self.capture()['summary']['adopted'], 0)
        with self.assertRaisesRegex(ValueError, 'verified page'):
            self.command('pack', bundle='pkg', capture='seal', mode='image')

    def test_capture_diff_checks_actual_values(self):
        self.tape('day', [(0, '0000000000000000'), (1, '0000000000000000')])
        self.tape('evening', [(1, '0000000000000000'), (0, '0000000000000001')])
        self.capture()
        self.capture('evening', 'seal-new')
        diff = self.command('capture-diff', before='seal', after='seal-new')
        self.assertEqual([row['slot'] for row in diff['changes']], [0])

    def test_conflicted_slot_cannot_appear_in_dispatch_origin(self):
        self.tape('day', [(0, '0102030405060708'), (1, 'aabbccddeeff0011'),
                          (0, '0102030405060709'), (2, '0000000000000000')])
        capture = self.capture()
        self.assertEqual(capture['findings'][0]['ranges'], [[4, 25], [46, 67]])
        bundle = self.command('pack', bundle='dispatch', capture='seal', mode='image')
        self.assertEqual(bundle['pages'], {'1': 'aabbccddeeff0011', '2': '0000000000000000'})
        self.assertEqual(bundle['source']['ranges'], {'1': [[25, 46]], '2': [[67, 88]]})
        self.assertEqual(bundle['source']['digest'], capture['digest'])
        self.assertEqual(capture, self.capture())

    def test_capture_comparison_does_not_join_same_slots_from_different_models(self):
        page = (0, '0102030405060708')
        self.tape('day', [page], model='sparrow')
        self.tape('evening', [page], model='swift')
        first = self.capture()
        second = self.capture('evening', 'second')
        self.assertEqual(first['pages'], second['pages'])
        self.assertNotEqual(first['digest'], second['digest'])
        with self.assertRaisesRegex(ValueError, 'same model'):
            self.command('capture-diff', before='seal', after='second')
        self.assertEqual(self.command('capture-view', capture='second')['model'], 'swift')
