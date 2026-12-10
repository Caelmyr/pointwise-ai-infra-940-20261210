from support import StoreTest


class TestProbes(StoreTest):
    def setUp(self):
        super().setUp()
        self.node(pages={'0': '0102030405060708', '2': '0000000000000000'})

    def test_scores_reflect_actual_bytes_and_requested_order(self):
        result = self.probe('query', [2, 0])
        self.assertEqual([(r['slot'], r['score']) for r in result['reads']], [(2, 0), (0, 36)])
        self.assertEqual(result['combined_score'], 36)

    def test_null_miss_does_not_join_zero_score(self):
        result = self.probe('query', [2, 1])
        self.assertIsNone(result['combined_score'])
        self.assertEqual([(r['hit'], r['score']) for r in result['reads']], [(True, 0), (False, None)])

    def test_snapshot_result_survives_eviction(self):
        original = self.probe('original', [0])
        self.command('evict', node='rack-a', slot=0)
        self.assertEqual(self.probe('original', [0]), original)
        self.assertEqual(self.command('probe-view', job='original'), original)
        self.assertIsNone(self.probe('fresh', [0])['combined_score'])

    def test_job_identity_includes_request_weights(self):
        result = self.probe('job', [0], query=[-1] * 8)
        self.assertEqual(result['combined_score'], -36)
        with self.assertRaisesRegex(ValueError, 'different probe'):
            self.probe('job', [0], query=[1] * 8)

    def test_diff_distinguishes_a_lost_slot(self):
        self.probe('before', [0, 2])
        self.command('evict', node='rack-a', slot=0)
        self.probe('after', [0, 2])
        diff = self.command('probe-diff', before='before', after='after')
        self.assertEqual((diff['lost'], diff['revisions']), ([0], [0, 1]))

    def test_timeline_pages_and_empty_rate(self):
        blank = self.command('probe-timeline', node='rack-a')
        self.assertIsNone(blank['summary']['hit_rate'])
        self.probe('first', [0])
        self.probe('second', [1, 0])
        first = self.command('probe-timeline', node='rack-a', limit=1)
        second = self.command('probe-timeline', node='rack-a', cursor=first['cursor'])
        self.assertEqual([row['job'] for row in second['jobs']], ['second'])
        self.assertEqual(second['summary']['hit_rate'], 0.5)

    def test_node_owned_snapshot_cannot_leak_from_other_node(self):
        self.node(name='rack-b', pages={'0': '0909090909090909'})
        original = self.probe('dispatch-check', [0])
        with self.assertRaisesRegex(ValueError, 'different node'):
            self.command('node-job', node='rack-b', job='dispatch-check')
        self.assertEqual(self.command('node-job', node='rack-a', job='dispatch-check'), original)
        probe = self.probe('new-check', [0], node='rack-b')
        self.assertEqual(probe['reads'][0]['score'], 72)
        self.assertEqual(original['reads'][0]['score'], 36)
        self.assertEqual(self.command('probe-timeline', node='rack-b')['jobs'], [probe])
