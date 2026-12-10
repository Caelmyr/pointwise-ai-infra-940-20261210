import io
import unittest

from rackcache.wire import service as wire


class TestWire(unittest.TestCase):
    def setUp(self):
        self.data = wire.encode([(4, '80010203040506ff'), (2, '0000000000000000')])

    def decode(self, chunks):
        state = wire.initial_checkpoint()
        all_pages = []
        for block in chunks:
            state, pages = wire.feed(state, block)
            all_pages.extend(pages)
        return state, all_pages

    def test_every_split_preserves_seal_pages_and_spans(self):
        expected = self.decode([self.data])
        self.assertEqual(expected, self.decode(bytes([b]) for b in self.data))
        for split in range(len(self.data) + 1):
            self.assertEqual(expected, self.decode([self.data[:split], self.data[split:]]))

    def test_half_open_ranges_use_original_bytes(self):
        _, pages = self.decode([self.data[:8], self.data[8:30], self.data[30:]])
        span_reconstruction = b''.join(self.data[p.start:p.end] for p in pages)
        self.assertEqual(span_reconstruction, self.data[4:-4])
        self.assertEqual(pages[0].end, pages[1].start)

    def test_finish_checks_terminal_state(self):
        state, rows = self.decode([self.data[:-1]])
        self.assertEqual(len(rows), 2)
        with self.assertRaisesRegex(ValueError, 'missing its seal'):
            wire.require_sealed(state)

    def test_rejects_false_seal_and_data_after_seal(self):
        with self.assertRaisesRegex(ValueError, 'seal count'):
            self.decode([self.data[:-2] + b'3\n'])
        with self.assertRaisesRegex(ValueError, 'bytes after seal'):
            self.decode([self.data, b'P'])

    def test_limits_partial_and_rejects_wrong_layout(self):
        with self.assertRaisesRegex(ValueError, 'framing limit'):
            self.decode([b'KP1\n', b'P' * 65])
        with self.assertRaisesRegex(ValueError, 'cache layout'):
            self.decode([b'KP1\nP 16 0000000000000000\n'])

    def test_bounded_scans_preserve_fingerprint(self):
        small = wire.inspect_file(io.BytesIO(self.data), 1)
        large = wire.inspect_file(io.BytesIO(self.data), 100)
        self.assertEqual(small['record_digest'], large['record_digest'])
        self.assertEqual(small['slots'], [2, 4])
        self.assertLessEqual(small['max_pending'], 64)

    def test_corrupt_checkpoint_is_rejected(self):
        checkpoint, _ = self.decode([self.data[:7]])
        checkpoint['offset'] += 1
        with self.assertRaisesRegex(ValueError, 'pending bytes'):
            wire.feed(checkpoint, self.data[7:])

    def test_every_short_prefix_reports_same_consumed_position(self):
        for end in range(len(self.data)):
            with self.subTest(end=end):
                prefix = self.data[:end]
                state, emitted = self.decode([prefix])
                individual = self.decode(bytes([byte]) for byte in prefix)
                self.assertEqual((state, emitted), individual)
                self.assertEqual(state['offset'], end)
                last_line_end = prefix.rfind(b'\n') + 1
                self.assertEqual(state['line_start'], last_line_end)
                self.assertEqual(bytes.fromhex(state['pending']), prefix[last_line_end:])
                with self.assertRaises(wire.WireError):
                    wire.require_sealed(state)

    def test_oversized_tape_record_buffers_do_not_hide_error_offset(self):
        state, _ = self.decode([self.data[:4], b'P' * 63])
        before = state.copy()
        with self.assertRaises(wire.WireError) as caught:
            wire.feed(state, b'xx\n')
        self.assertEqual(caught.exception.offset, 4)
        self.assertEqual(state, before)
        self.assertEqual(len(bytes.fromhex(state['pending'])), 63)
