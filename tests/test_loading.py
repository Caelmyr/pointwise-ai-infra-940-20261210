from support import StoreTest


class TestLoading(StoreTest):
    def test_image_replaces_unlisted_warm_page(self):
        self.node(pages={'1': 'aabbccddeeff0011'})
        self.manufacture()
        receipt = self.install()
        self.assertEqual(receipt['removed'], [1])
        self.assertEqual(self.command('resident', node='rack-a')['pages'],
                         {'0': '0102030405060708', '2': '0000000000000000'})

    def test_overlay_preserves_unlisted_warm_page(self):
        self.node(pages={'1': 'aabbccddeeff0011'})
        self.manufacture(mode='overlay')
        self.assertEqual(self.install()['retained'], [1])
        self.assertEqual(self.command('resident', node='rack-a')['pages']['1'], 'aabbccddeeff0011')

    def test_incompatible_node_or_model_remains_pristine(self):
        self.node(profile='legacy')
        self.manufacture(mode='overlay')
        self.assertFalse(self.command('compatibility', bundle='dispatch', node='rack-a')['eligible'])
        with self.assertRaisesRegex(ValueError, 'does not support'):
            self.install()
        self.node(name='rack-b', model='other')
        with self.assertRaisesRegex(ValueError, 'different model'):
            self.install(node='rack-b')
        self.assertEqual(self.command('resident', node='rack-b')['revision'], 0)
        self.assertEqual(self.command('resident', node='rack-a')['resident_pages'], 0)

    def test_replay_does_not_write_a_second_install(self):
        self.node()
        self.manufacture()
        first = self.install()
        second = self.install()
        self.assertEqual(first, second)
        audit = self.command('install-trace', bundle='dispatch', node='rack-a')
        self.assertEqual((audit['revision'], audit['receipts']), (1, [first]))

    def test_ticket_cannot_switch_node(self):
        self.node()
        self.node(name='rack-b')
        self.manufacture()
        self.install()
        with self.assertRaisesRegex(ValueError, 'already bound'):
            self.install(node='rack-b')
        self.assertEqual(self.command('resident', node='rack-b')['revision'], 0)

    def test_receipt_probe_marks_missing_and_replaced_pages(self):
        self.node()
        self.manufacture()
        self.install()
        self.command('evict', node='rack-a', slot=0)
        self.manufacture(bundle='change', mode='overlay', pages={'2': 'aabbccddeeff0011'})
        self.install(ticket='change', bundle='change')
        result = self.command('check-install', ticket='load-1')
        self.assertEqual((result['missing'], result['changed']), ([0], [2]))
        self.assertEqual((result['installed_revision'], result['current_revision']), (1, 3))

    def test_install_receipt_commit_rolls_back_resident_change_on_failure(self):
        import sqlite3

        self.node(pages={'1': 'aabbccddeeff0011'})
        self.manufacture()
        self.db.execute('''CREATE TEMP TRIGGER deny_receipt BEFORE INSERT ON installs
                           BEGIN SELECT raise(abort, 'receipt journal unavailable'); END''')
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'journal unavailable'):
            self.install()
        state = self.command('resident', node='rack-a')
        self.assertEqual(state['pages'], {'1': 'aabbccddeeff0011'})
        self.assertEqual(state['revision'], 0)
        self.assertEqual(self.command('installs', node='rack-a')['receipts'], [])
        self.assertEqual(len(self.command('node-history', node='rack-a')['changes']), 1)
        self.db.execute('DROP TRIGGER deny_receipt')
        self.assertEqual(self.install()['removed'], [1])

    def test_successful_retry_after_eviction_keeps_original_install_revision(self):
        original_page = {'0': '0102030405060708'}
        self.node(pages={'1': 'aabbccddeeff0011'})
        self.manufacture(mode='overlay', pages=original_page)
        original = self.install()
        self.command('evict', node='rack-a', slot=0)
        report = self.command('check-install', ticket='load-1')
        self.assertEqual(report['missing'], [0])
        self.assertEqual(self.install(), original)
        self.assertEqual(self.command('resident', node='rack-a')['pages'], {'1': 'aabbccddeeff0011'})
        self.assertEqual(self.command('installs', node='rack-a', after=1)['receipts'], [])
