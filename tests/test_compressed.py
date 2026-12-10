"""Tests for KP1-C compressed members, slice reconciliation and receipt repair."""
import tempfile
import unittest
import zlib
from pathlib import Path

from rackcache import cverify
from rackcache.wire import service as wire
from rackcache.wire.decoder import WireError
from support import StoreTest, external


def zmember(payload):
    if isinstance(payload, str):
        payload = payload.encode()
    return zlib.compress(payload)


def c_record(member):
    return b'C %d\n' % len(member) + member + b'\n'


def make_tape(records, count):
    return b'KP1\n' + b''.join(records) + f'Z {count}\n'.encode('ascii')


def decode_whole(data):
    checkpoint, parsed = wire.feed_full(wire.initial_checkpoint(), data)
    wire.require_sealed(checkpoint)
    return parsed


def decode_chunks(data, width):
    checkpoint = wire.initial_checkpoint()
    aggregated = []
    slices, quarantines = [], []
    for start in range(0, len(data), width):
        checkpoint, parsed = wire.feed_full(checkpoint, data[start:start + width])
        slices.extend(parsed.slices)
        quarantines.extend(parsed.quarantine)
    wire.require_sealed(checkpoint)
    return slices, quarantines, checkpoint


class TestCompressedDecoder(unittest.TestCase):
    def test_scenario_tape_decodes_slices_and_quarantine_with_global_ranges(self):
        tape, roles = cverify.build_main_tape()
        parsed = decode_whole(tape)
        self.assertEqual(parsed.checkpoint.count, 4)
        self.assertEqual(len(parsed.pages), 0)
        self.assertEqual(len(parsed.slices), 4)  # two F in member 1 + one + one
        self.assertEqual([(s.slot, s.offset, s.value) for s in parsed.slices], [
            (0, 0, '0102030405'), (1, 0, 'aabb'),
            (0, 3, '0405060708'), (2, 0, '0000000000000000'),
        ])
        self.assertEqual({s.start for s in parsed.slices},
                         {roles[0]['range'][0], roles[2]['range'][0], roles[3]['range'][0]})
        self.assertEqual(len(parsed.quarantine), 1)
        bad = parsed.quarantine[0]
        self.assertEqual([bad.start, bad.end], roles[1]['range'])
        self.assertEqual([bad.outer_start, bad.outer_end], roles[1]['outer_range'])
        self.assertIn('truncated', bad.reason)

    def test_whole_byte_and_random_splits_emit_identical_records(self):
        tape, _ = cverify.build_main_tape()
        baseline = decode_whole(tape)
        expected_slices = baseline.slices
        expected_quar = baseline.quarantine
        for width in (1, 2, 3, 7):
            slices, quar, checkpoint = decode_chunks(tape, width)
            self.assertEqual(slices, expected_slices, f'width {width} slices')
            self.assertEqual(quar, expected_quar, f'width {width} quarantine')
            self.assertEqual(checkpoint['phase'], 'sealed')
        blocks = cverify.random_blocks(tape, seed=99, max_width=4)
        checkpoint = wire.initial_checkpoint()
        slices, quar = [], []
        offset = 0
        for block in blocks:
            checkpoint, parsed = wire.feed_full(checkpoint, block)
            slices.extend(parsed.slices)
            quar.extend(parsed.quarantine)
            offset += len(block)
        self.assertEqual(offset, len(tape))
        wire.require_sealed(checkpoint)
        self.assertEqual(slices, expected_slices)
        self.assertEqual(quar, expected_quar)

    def test_resume_across_length_body_and_tail_stops_matches_one_shot(self):
        tape, roles = cverify.build_main_tape()
        cuts = [
            roles[0]['record_range'][0] + 3,   # inside the C length digits
            roles[0]['range'][0] + 4,           # inside the compressed body
            roles[0]['range'][1],                # body complete, tail LF pending
            roles[0]['outer_range'][1],          # after the locating LF
        ]
        checkpoint = wire.initial_checkpoint()
        previous = 0
        all_slices, all_quar = [], []
        for cut in cuts + [len(tape)]:
            checkpoint, parsed = wire.feed_full(checkpoint, tape[previous:cut])
            all_slices.extend(parsed.slices)
            all_quar.extend(parsed.quarantine)
            previous = cut
        wire.require_sealed(checkpoint)
        baseline = decode_whole(tape)
        self.assertEqual(all_slices, baseline.slices)
        self.assertEqual(all_quar, baseline.quarantine)

    def test_each_member_content_failure_is_isolated_but_counted(self):
        good = zmember(b'F 0 0 01020304\n')
        cases = {
            'truncated': zlib.compress(b'F 0 0 01020304\n')[:-4],
            'checksum': good[:-1] + bytes([good[-1] ^ 0xFF]),
            'too-large': zlib.compress(b'x' * 300),
            'second-member': good + good,
            'trailing-bytes': good + b'EXTRA',
            'bad-hex': zmember(b'F 0 0 zz\n'),
            'uppercase-hex': zmember(b'F 0 0 AABB\n'),
            'odd-hex': zmember(b'F 0 0 abc\n'),
            'slot-too-high': zmember(b'F 16 0 00\n'),
            'crosses-page': zmember(b'F 0 7 0000\n'),
            'missing-final-lf': zmember(b'F 0 0 00'),
            'blank-line': zmember(b'F 0 0 00\n\n'),
        }
        for name, member in cases.items():
            with self.subTest(case=name):
                data = make_tape([c_record(member)], 1)
                parsed = decode_whole(data)
                self.assertEqual(parsed.slices, [], name)
                self.assertEqual(len(parsed.quarantine), 1, name)
                self.assertTrue(parsed.quarantine[0].reason, name)
                self.assertEqual(parsed.checkpoint.count, 1, name)

    def test_trusted_member_with_one_bad_line_discards_all_f_lines(self):
        member = zmember(b'F 0 0 0102\nF 0 2 0304\nF 0 4 zz\n')
        parsed = decode_whole(make_tape([c_record(member)], 1))
        self.assertEqual(parsed.slices, [])
        self.assertEqual(len(parsed.quarantine), 1)
        self.assertIn('illegal F record on line 3', parsed.quarantine[0].reason)

    def test_outer_framing_errors_cannot_seal(self):
        with self.assertRaises(WireError) as caught:
            decode_whole(b'KP1\nC 0\nZ 0\n')
        self.assertEqual(caught.exception.offset, 4)
        with self.assertRaises(WireError):
            decode_whole(b'KP1\nC 01\nZ 01\n')
        with self.assertRaisesRegex(WireError, 'exceeds 512'):
            decode_whole(b'KP1\nC 513\n')
        # Declared length locates the trailing LF; a different byte is fatal.
        bad_tail = b'KP1\nC 3\nabcX\nZ 1\n'
        with self.assertRaises(WireError) as caught:
            decode_whole(bad_tail)
        self.assertEqual(caught.exception.offset, 11)
        with self.assertRaisesRegex(WireError, 'seal count'):
            decode_whole(make_tape([c_record(zmember(b'F 0 0 00\n'))], 0))

    def test_incomplete_c_at_end_is_not_sealed(self):
        checkpoint, parsed = wire.feed_full(wire.initial_checkpoint(), b'KP1\nC 4\nabcd')
        self.assertEqual(checkpoint['phase'], 'records')
        self.assertEqual(checkpoint['c_stage'], 'tail')
        with self.assertRaisesRegex(ValueError, 'missing its seal'):
            wire.require_sealed(checkpoint)
        checkpoint2, _ = wire.feed_full(wire.initial_checkpoint(), b'KP1\nC 8\nabc')
        self.assertEqual(checkpoint2['c_stage'], 'body')
        self.assertEqual(bytes.fromhex(checkpoint2['c_body']), b'abc')

    def test_length_512_is_accepted_as_a_declared_boundary(self):
        checkpoint, _ = wire.feed_full(wire.initial_checkpoint(), b'KP1\nC 512\n')
        self.assertEqual(checkpoint['c_len'], 512)
        self.assertEqual(checkpoint['c_stage'], 'body')
        # The persisted checkpoint must round-trip through validation.
        from rackcache.wire.contracts import Checkpoint
        Checkpoint.load(checkpoint)


class TestCompressedStoreFlow(StoreTest):
    def upload(self, name, data, width=3):
        self.command('open', tape=name, model='sparrow')
        offset = 0
        for start in range(0, len(data), width):
            block = data[start:start + width]
            self.command('append', tape=name, offset=offset, block=block)
            offset += len(block)

    def test_main_scenario_seal_dispatch_install_probe_repair(self):
        tape, roles = cverify.build_main_tape()
        self.upload('cshift', tape, width=4)
        status = self.command('upload-status', tape='cshift')
        self.assertEqual((status['record_count'], status['trusted_c_members'],
                          status['quarantined_c_members']), (4, 3, 1))
        seal = self.command('capture', tape='cshift', capture='seal')
        self.assertEqual(seal['pages'], {'0': '0102030405060708', '2': '0000000000000000'})
        by_slot = {f['slot']: f for f in seal['findings']}
        self.assertEqual(by_slot[0]['ranges'], [roles[0]['range'], roles[2]['range']])
        self.assertEqual(by_slot[1]['status'], 'incomplete')
        self.assertEqual(seal['quarantined'][0]['range'], roles[1]['range'])

        dispatch = self.command('dispatch', capture='seal', bundle='delivery')
        self.assertEqual(dispatch['mode'], 'overlay')
        self.assertTrue(dispatch['dispatch_reused'] is False)
        # A second capture name and bundle name cannot mint a second delivery.
        self.command('capture', tape='cshift', capture='seal-alias')
        repeat = self.command('dispatch', capture='seal-alias', bundle='delivery-alias')
        self.assertTrue(repeat['dispatch_reused'])
        self.assertEqual(repeat['bundle'], 'delivery')
        with self.assertRaisesRegex(ValueError, 'unknown bundle'):
            self.command('bundle', bundle='delivery-alias')
        self.assertEqual(self.command('dispatch-view', tape='cshift')['bundle'], 'delivery')

        self.node(name='legacy', profile='legacy')
        self.node(name='modern', profile='modern', pages={'1': 'aabbccddeeff0011'})
        with self.assertRaisesRegex(ValueError, 'does not support overlay'):
            self.command('install', ticket='legacy-load', bundle='delivery', node='legacy')
        self.assertEqual(self.command('resident', node='legacy')['revision'], 0)
        receipt = self.command('install', ticket='modern-load', bundle='delivery', node='modern')
        self.assertEqual((receipt['mode'], receipt['installed'], receipt['retained']),
                         ('overlay', [0, 2], [1]))
        probe = self.probe('proof', [0, 1, 2], node='modern')
        self.assertEqual([r['value'] for r in probe['reads']],
                         ['0102030405060708', 'aabbccddeeff0011', '0000000000000000'])
        self.assertEqual(probe['combined_score'], 1328)

        self.command('evict', node='modern', slot=0)
        miss = self.probe('after-evict', [0, 1, 2], node='modern')
        self.assertIsNone(miss['reads'][0]['value'])
        repair = self.command('repair', request='fix-0', ticket='modern-load', slot=0)
        self.assertEqual((repair['value'], repair['revision'], repair['applied']),
                         ('0102030405060708', 3, True))
        replay = self.command('repair', request='fix-0', ticket='modern-load', slot=0)
        self.assertEqual(replay, repair)
        after = self.probe('after-repair', [0, 1, 2], node='modern')
        self.assertEqual([r['value'] for r in after['reads']],
                         ['0102030405060708', 'aabbccddeeff0011', '0000000000000000'])
        history = self.command('node-history', node='modern')
        self.assertIn('repair', [c['action'] for c in history['changes']])

    def test_repair_guards_refuse_undelivered_cross_node_and_live_pages(self):
        tape, _ = cverify.build_main_tape()
        self.upload('cshift', tape)
        self.command('capture', tape='cshift', capture='seal')
        self.command('dispatch', capture='seal', bundle='delivery')
        self.node(name='modern', profile='modern', pages={'1': 'aabbccddeeff0011'})
        self.node(name='other', profile='legacy')
        self.command('install', ticket='load', bundle='delivery', node='modern')
        self.command('evict', node='modern', slot=0)
        self.command('repair', request='fix', ticket='load', slot=0)
        with self.assertRaisesRegex(ValueError, 'not written by receipt'):
            self.command('repair', request='fix-page1', ticket='load', slot=1)
        with self.assertRaisesRegex(ValueError, 'bound to node'):
            self.command('repair', request='fix-cross', ticket='load', slot=0, node='other')
        with self.assertRaisesRegex(ValueError, 'still resident'):
            self.command('repair', request='fix-live', ticket='load', slot=0)
        self.assertEqual(self.command('resident', node='modern')['pages'], {
            '0': '0102030405060708', '1': 'aabbccddeeff0011', '2': '0000000000000000'})
        self.assertEqual(self.command('resident', node='other')['revision'], 0)
        self.assertEqual(self.command('repair-history', ticket='load')['repairs'][0]['request'], 'fix')

    def test_dispatch_requires_c_tape_and_adopted_pages(self):
        self.tape('plain', [(0, '0102030405060708')])
        self.command('capture', tape='plain', capture='plain-seal')
        with self.assertRaisesRegex(ValueError, 'KP1-C tape'):
            self.command('dispatch', capture='plain-seal', bundle='should-not-exist')
        # Only an incomplete slice: sealed but no deliverable page.
        incomplete = make_tape([c_record(zmember(b'F 1 0 aabb\n'))], 1)
        self.upload('partial', incomplete, width=2)
        seal = self.command('capture', tape='partial', capture='partial-seal')
        self.assertEqual(seal['pages'], {})
        with self.assertRaisesRegex(ValueError, 'nothing to dispatch'):
            self.command('dispatch', capture='partial-seal', bundle='no-artifact')
        with self.assertRaisesRegex(ValueError, 'no dispatch binding'):
            self.command('dispatch-view', tape='partial')
        with self.assertRaisesRegex(ValueError, 'unknown bundle'):
            self.command('bundle', bundle='no-artifact')

    def test_conflict_counterexample_keeps_count_and_blocks_page0(self):
        tape = cverify.build_conflict_tape()
        self.upload('conflict', tape, width=5)
        status = self.command('upload-status', tape='conflict')
        self.assertEqual(status['record_count'], 4)
        seal = self.command('capture', tape='conflict', capture='conflict-seal')
        self.assertEqual(seal['count'], 4)
        evidence = self.command('page-evidence', capture='conflict-seal', slot=0)
        self.assertEqual(evidence['status'], 'conflict')
        self.assertIn({'offset': 3, 'values': ['04', 'ff']}, evidence['clashes'])
        self.assertEqual(seal['pages'], {'2': '0000000000000000'})
        dispatch = self.command('dispatch', capture='conflict-seal', bundle='conflict-delivery')
        self.assertEqual(dispatch['pages'], {'2': '0000000000000000'})

    def test_repair_persists_across_database_reopen(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'repair.db'
            tape, _ = cverify.build_main_tape()
            external(path, 'open', tape='cshift', model='sparrow')
            offset = 0
            for start in range(0, len(tape), 3):
                block = tape[start:start + 3]
                external(path, 'append', tape='cshift', offset=offset, block=block)
                offset += len(block)
            external(path, 'capture', tape='cshift', capture='seal')
            external(path, 'dispatch', capture='seal', bundle='delivery')
            external(path, 'node', node='modern', model='sparrow', profile='modern',
                     pages={'1': 'aabbccddeeff0011'})
            external(path, 'install', ticket='load', bundle='delivery', node='modern')
            external(path, 'evict', node='modern', slot=0)
            repair = external(path, 'repair', request='persist-fix', ticket='load', slot=0)
            self.assertEqual(repair['revision'], 3)
            # Reopen like a值班 restart: record and receipt are queryable and
            # a new probe reads the restored bytes.
            stored = external(path, 'repair-view', request='persist-fix')
            self.assertEqual(stored['value'], '0102030405060708')
            receipt = external(path, 'receipt', ticket='load')
            self.assertEqual(receipt['ticket'], 'load')
            replay = external(path, 'repair', request='persist-fix', ticket='load', slot=0)
            self.assertEqual(replay, repair)
            probe = external(path, 'probe', job='restart-proof', node='modern', slots=[0, 1, 2])
            self.assertEqual([r['value'] for r in probe['reads']],
                             ['0102030405060708', 'aabbccddeeff0011', '0000000000000000'])


class TestAcceptanceEntry(unittest.TestCase):
    def test_rerunnable_acceptance_report_is_all_pass(self):
        report = cverify.run_acceptance()
        self.assertTrue(report['ok'], json_dumps(report))
        self.assertEqual(len(report['checks']), 17)
        self.assertTrue(all(item['ok'] for item in report['checks']))


def json_dumps(report):
    import json
    return json.dumps(report, ensure_ascii=False)[:2000]


if __name__ == '__main__':
    unittest.main()
