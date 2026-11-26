"""Check rectangular, split-credit, and overlap invariants independently of RTL."""
import unittest

from analysis.model import predict
from analysis.study import CORE
from research.model import Channel, output_stationary, stationary_operand


class ResearchModelTests(unittest.TestCase):
    def test_shared_square_reproduces_reference(self):
        for n, p, b in CORE:
            with self.subTest(n=n, p=p, b=b):
                ref = predict(n, p, b)
                model = output_stationary(n, n, n, p, Channel(b))
                self.assertEqual((model.compute, model.a_words + model.b_words),
                                 (ref.compute_cycles, ref.input_words))
                self.assertEqual(output_stationary(n, n, n, p, Channel(b, b//2)).compute,
                                 model.compute)

    def test_fringe_has_only_live_rows_and_columns(self):
        single_pe = output_stationary(1, 7, 1, 8, Channel(2))
        self.assertEqual((single_pe.steps, single_pe.compute), (7, 8))
        fringe = output_stationary(5, 3, 6, 4, Channel(8))
        self.assertEqual((fringe.capture, fringe.a_words, fringe.b_words), (4, 30, 36))

    def test_overlap_preserves_work_and_one_terminal_drain(self):
        normal = output_stationary(16, 16, 16, 8, Channel(16))
        overlap = output_stationary(16, 16, 16, 8, Channel(16), overlap=True)
        self.assertEqual((overlap.a_words, overlap.b_words), (normal.a_words, normal.b_words))
        self.assertEqual((overlap.steps, overlap.capture, overlap.compute), (78, 1, 79))
        self.assertGreater(output_stationary(16, 16, 16, 8, Channel(4), overlap=True).input_stall, 0)
        with self.assertRaises(ValueError):
            output_stationary(16, 4, 16, 8, Channel(16), overlap=True)

    def test_stationary_mappings_are_transposes_with_reversed_credits(self):
        ws = stationary_operand(3, 9, 7, 4, Channel(8, 2), 'ws', 3)
        is_ = stationary_operand(7, 9, 3, 4, Channel(8, 6), 'is', 3)
        self.assertEqual(ws.compute, is_.compute)
        self.assertEqual((ws.a_words, ws.b_words), (is_.b_words, is_.a_words))
        self.assertEqual(ws.partial_words, 2*3*7*2)
        self.assertEqual(ws.partial_words, is_.partial_words)
        self.assertGreater(ws.partial_stall, 0)
