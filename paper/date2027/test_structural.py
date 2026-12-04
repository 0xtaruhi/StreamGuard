"""Small independent generator/protocol regressions; no vendor tools needed."""
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from structural_benchmarks import SPECS, design, testbench


class StructuralProtocolTests(unittest.TestCase):
    def test_declared_scales_and_blocks(self):
        self.assertEqual(sorted(len(s.channels) for s in SPECS.values()), [9, 10, 17, 20, 33, 40, 65])
        self.assertEqual(sum(s.modules for s in SPECS.values()), 44)
        for spec in SPECS.values():
            self.assertEqual(len(spec.blocks), spec.modules)
            self.assertTrue(all(spec.n % b == 0 for b in spec.blocks))
            self.assertEqual(len(set(spec.channels)), len(spec.channels))

    def test_depths_are_only_method_difference(self):
        for spec in SPECS.values():
            shallow = design(spec, {c: 2 for c in spec.channels})
            deep = design(spec, {c: spec.n for c in spec.channels})
            normalize = lambda s: re.sub(r"depth=\d+", "depth=DEPTH", s)
            self.assertEqual(normalize(shallow), normalize(deep))
            self.assertNotIn("__SYNTHESIS__", deep)
            self.assertEqual(deep.count("#pragma HLS stream variable="), len(spec.channels))
            self.assertEqual(deep.count("#pragma HLS inline off"), 3*spec.modules+2)

    def test_numerical_reference_and_single_invocation(self):
        for spec in SPECS.values():
            text = testbench(spec)
            self.assertEqual(text.count("top(input, output);"), 1)
            self.assertIn("double mean=0", text)
            self.assertIn("!std::isfinite(output[i])", text)
            self.assertIn("return 1;", text)
            self.assertNotIn("__SYNTHESIS__", text)

    def test_reject_missing_or_extra_fifo(self):
        spec = next(iter(SPECS.values()))
        with self.assertRaises(AssertionError):
            design(spec, {})
        with self.assertRaises(AssertionError):
            design(spec, {**{c: 2 for c in spec.channels}, "not_a_fifo": 2})

    def test_margin_policy_keeps_other_channels(self):
        for spec in SPECS.values():
            base = {c: 2 for c in spec.channels}
            margin = base.copy()
            for i, block in enumerate(spec.blocks):
                margin[f"b{i}"] = max(base[f"b{i}"], min(spec.n, block+1))
            self.assertTrue(all(margin[c] == base[c] for c in base if not c.startswith("b")))
            self.assertTrue(all(2 <= d <= spec.n for d in margin.values()))


if __name__ == "__main__":
    unittest.main()
