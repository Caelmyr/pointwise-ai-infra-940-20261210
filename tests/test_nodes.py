from support import StoreTest


class TestNodes(StoreTest):
    def test_registration_preserves_explicit_zero(self):
        result = self.node(pages={'5': '0000000000000000'})
        self.assertEqual(result['pages'], {'5': '0000000000000000'})
        self.assertEqual(result['revision'], 0)

    def test_profile_restrictions_are_public(self):
        self.assertEqual(self.node(profile='legacy')['accepts'], ['image'])
        self.assertEqual(self.node(name='rack-b')['accepts'], ['image', 'overlay'])

    def test_duplicate_registration_keeps_resident_inventory(self):
        self.node(pages={'8': '0102030405060708'})
        with self.assertRaisesRegex(ValueError, 'already registered'):
            self.node()
        self.assertEqual(self.command('resident', node='rack-a')['resident_pages'], 1)

    def test_evict_occurs_once_and_records_revision(self):
        self.node(pages={'1': '0102030405060708', '2': '0000000000000000'})
        for expected in (True, False):
            result = self.command('evict', node='rack-a', slot=1)
            self.assertEqual((result['evicted'], result['revision']), (expected, 1))
        history = self.command('node-history', node='rack-a')['changes']
        self.assertEqual([item['action'] for item in history], ['register', 'evict'])
        self.assertEqual(self.command('resident', node='rack-a')['pages'], {'2': '0000000000000000'})

    def test_eviction_rejects_stale_observed_revision(self):
        self.node(pages={'1': '0102030405060708', '2': '0000000000000000'})
        self.command('evict', node='rack-a', slot=1)
        with self.assertRaisesRegex(ValueError, 'different node revision'):
            self.command('evict-many', node='rack-a', slots=[2], revision=0)
        state = self.command('resident-slots', node='rack-a', slots=[1, 2])
        self.assertEqual((state['resident'], state['absent']), ([2], [1]))

    def test_batch_eviction_is_one_change(self):
        self.node(pages={'1': '0102030405060708', '2': '0000000000000000'})
        result = self.command('evict-many', node='rack-a', slots=[2, 3, 1], revision=0)
        self.assertEqual((result['evicted'], result['revision']), ([1, 2], 1))
        history = self.command('node-history', node='rack-a', since=1)
        self.assertEqual(history['changes'][0]['detail']['slots'], [1, 2])

    def test_node_history_paginates_across_distinct_revisions(self):
        self.node(pages={'0': '0102030405060708', '2': '0000000000000000'})
        self.command('evict', node='rack-a', slot=0)
        self.command('evict', node='rack-a', slot=2)
        revisions = []
        cursor = 0
        while True:
            batch = self.command('node-history', node='rack-a', since=cursor, limit=1)
            self.assertEqual(batch['revision'], 2)
            if not batch['changes']:
                break
            revisions.append(batch['changes'][0]['revision'])
            cursor = batch['next']
        self.assertEqual(revisions, [0, 1, 2])
        self.assertEqual(cursor, 3)
