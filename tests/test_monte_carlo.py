"""Protect the factorial design, matching keys, and traffic controls."""
from collections import Counter
import json
from math import gcd
import unittest

import numpy as np

from research.monte_carlo.design import PLAN, definition_hash, expand, traces_for
from research.monte_carlo.hardware import route_plan
from research.monte_carlo.report import contrasts, distribution


class MonteCarloDesignTests(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(PLAN.read_text())

    def test_full_matrix_and_hardware_selection(self):
        designs = expand(self.plan)
        self.assertEqual(len(designs), 10368)
        self.assertEqual(len({d.layout for d in designs}), 864)
        self.assertEqual(len(route_plan(self.plan, designs)), 96)
        self.assertEqual(len({d.key for d in designs}), len(designs))
        for d in designs:
            layout = d.layout
            group = layout.lanes*layout.word_bits
            self.assertEqual(layout.p % layout.lanes, 0)
            self.assertGreaterEqual(layout.fifo_bits, group+layout.link_bits-gcd(group, layout.link_bits))

    def test_interaction_changes_only_release_and_lane_width(self):
        designs = expand(self.plan)
        pairs = contrasts(designs, self.plan)
        for pair in (row for row in pairs if row['factor'] == 'lanes-by-early-drain'):
            fields = ('control_config_id', 'variant_config_id', 'second_control_config_id',
                      'second_variant_config_id')
            choices = [designs[pair[field]] for field in fields]
            controls = [dict(d.row()) for d in choices]
            self.assertEqual([d.layout.release for d in choices], ['wait-all', 'early']*2)
            self.assertGreater(choices[2].layout.lanes, choices[0].layout.lanes)
            self.assertEqual(choices[0].layout.lanes, choices[1].layout.lanes)
            self.assertEqual(choices[2].layout.lanes, choices[3].layout.lanes)
            for row in controls:
                for field in ('config_id', 'key', 'release', 'lanes'):
                    row.pop(field)
            self.assertEqual(controls, controls[:1]*4)

    def test_two_rounds_with_no_duplicate_seeds_per_profile(self):
        self.plan.update(trace_cycles=256, trials_per_round=2)
        trace, rows = traces_for(self.plan)
        replay, replay_rows = traces_for(self.plan)
        np.testing.assert_array_equal(trace, replay)
        self.assertEqual(rows, replay_rows)
        self.assertEqual(Counter(r['round'] for r in rows), {0: 1, 1: 16, 2: 16})
        self.assertEqual(len({(r['profile'], r['seed']) for r in rows}), len(rows))
        keyed = {(r['profile'], r['seed']): r['trace_id'] for r in rows}
        seed = self.plan['seed']
        np.testing.assert_array_equal(trace[keyed['iid-input75', seed], 0],
                                      trace[keyed['iid-both75', seed], 0])
        np.testing.assert_array_equal(trace[keyed['iid-output75', seed], 1],
                                      trace[keyed['iid-both75', seed], 1])
        self.assertTrue(trace[keyed['ready', 0]].all())
        other = dict(self.plan, seed=5796, rounds=3)
        self.assertEqual(definition_hash(other), definition_hash(self.plan))

    def test_distribution_keeps_control_and_quantile_meanings(self):
        single = distribution(np.array([[[12]]]))
        np.testing.assert_array_equal(single[0, 0], [1, 12, 0, 12, 12, 12, 12, 12, 12, 12])
        repeated = distribution(np.array([[[1], [2], [3], [4]]]))
        self.assertEqual(repeated[0, 0, 6], 2.5)
        self.assertGreater(repeated[0, 0, 2], 0)
