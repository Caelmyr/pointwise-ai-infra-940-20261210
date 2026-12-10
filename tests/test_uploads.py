from pathlib import Path
import tempfile

from rackcache.wire import service as wire
from support import StoreTest, external


class TestUploads(StoreTest):
    def setUp(self):
        super().setUp()
        self.command('open', tape='day', model='sparrow')
        self.data = wire.encode([(0, '0102030405060708')])

    def append(self, offset, block):
        return self.command('append', tape='day', offset=offset, block=block)

    def test_split_record_survives_connection_restart(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'tape.db'
            external(path, 'open', tape='run', model='sparrow')
            first = external(path, 'append', tape='run', offset=0, block=self.data[:9])
            self.assertEqual(first['pending_bytes'], 5)
            end = external(path, 'append', tape='run', offset=9, block=self.data[9:])
            capture = external(path, 'capture', capture='evidence', tape='run')
            self.assertEqual(end['phase'], 'sealed')
            self.assertEqual(capture['pages']['0'], '0102030405060708')

    def test_exact_retry_preserves_next_offset(self):
        self.append(0, self.data[:8])
        result = self.append(8, self.data[8:])
        retry = self.append(0, self.data[:8])
        self.assertTrue(retry['retried'])
        self.assertEqual(retry['offset'], result['offset'])
        self.assertEqual(self.command('upload-status', tape='day')['chunks'], 2)

    def test_gap_and_changed_retry_refused(self):
        with self.assertRaisesRegex(ValueError, 'next byte'):
            self.append(1, self.data)
        self.append(0, self.data[:4])
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            self.append(0, b'KP2\n')
        self.assertEqual(self.command('upload-status', tape='day')['offset'], 4)

    def test_rejected_fragment_leaves_no_pages_or_cursor(self):
        with self.assertRaisesRegex(ValueError, 'unrecognized'):
            self.append(0, self.data[:-4] + b'broken\n')
        trace = self.command('upload-log', tape='day')
        self.assertEqual(trace['records'], [])
        self.assertEqual(trace['offset'], 0)
        self.assertEqual(self.append(0, self.data)['record_count'], 1)

    def test_spans_and_fragments_have_independent_cursor(self):
        self.append(0, self.data[:9])
        self.append(9, self.data[9:])
        trace = self.command('upload-log', tape='day', limit=1)
        self.assertEqual(trace['next_fragment'], 9)
        self.assertEqual(trace['next_record'], len(self.data) - 4)
        tail = self.command('upload-log', tape='day', start=9)
        self.assertEqual([part['range'] for part in tail['fragments']], [[9, len(self.data)]])

    def test_reopen_cannot_rebind_model(self):
        with self.assertRaisesRegex(ValueError, 'different model'):
            self.command('open', tape='day', model='orbit')

    def test_valid_page_and_invalid_tail_rollback_together(self):
        self.append(0, b'KP1\n')
        before = self.command('upload-status', tape='day')
        valid = b'P 2 0909090909090909\n'
        with self.assertRaisesRegex(ValueError, 'seal count'):
            self.append(4, valid + b'Z 2\n')
        self.assertEqual(self.command('upload-status', tape='day'), before)
        self.assertEqual(self.command('upload-log', tape='day')['records'], [])
        self.append(4, valid + b'Z 1\n')
        after = self.command('capture', tape='day', capture='verified')
        self.assertEqual(after['pages'], {'2': '0909090909090909'})
        self.assertEqual(after['findings'][0]['ranges'], [[4, 25]])

    def test_failed_resume_retains_original_partial_line_on_disk(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'resume.db'
            external(path, 'open', tape='run', model='sparrow')
            head = self.data[:12]
            first = external(path, 'append', tape='run', offset=0, block=head)
            with self.assertRaisesRegex(ValueError, 'unrecognized'):
                external(path, 'append', tape='run', offset=12, block=b'zzz\n')
            state = external(path, 'upload-status', tape='run')
            self.assertEqual(state['offset'], 12)
            self.assertEqual(state['pending_bytes'], first['pending_bytes'])
            external(path, 'append', tape='run', offset=12, block=self.data[12:])
            retry = external(path, 'append', tape='run', offset=0, block=head)
            self.assertTrue(retry['retried'])
            sealed = external(path, 'capture', tape='run', capture='recovered')
            self.assertEqual(sealed['count'], 1)
            self.assertEqual(sealed['findings'][0]['ranges'], [[4, 25]])
