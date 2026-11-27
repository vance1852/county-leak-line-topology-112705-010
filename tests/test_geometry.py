"""几何与拓扑换算的单元测试。"""
import unittest

from storage.geometry import (
    Range,
    build_chain,
    map_distance_interval,
    merge_ranges,
    subtract_ranges,
)
from storage.topology import parse_policy

POLICY = {
    "segments": {
        "s1": {"length_m": 10, "areas": ["north"]},
        "s2": {"length_m": 12, "areas": ["north", "middle"], "cuts_m": [6]},
        "s3": {"length_m": 10, "areas": ["south"]},
    },
    "harnesses": {
        "H1": {"end_A": ["s1", "s2"], "end_B": ["-s2", "-s1"]},
        "H2": {"end_A": ["-s2"], "end_B": ["s3"]},
    },
    "dry_s": 30,
}


class TestRange(unittest.TestCase):
    def test_merge_and_subtract(self):
        self.assertEqual(merge_ranges([Range(1, 2), Range(2, 3)]), [Range(1, 3)])
        self.assertEqual(
            subtract_ranges([Range(0, 10)], [Range(4, 6)]),
            [Range(0, 4), Range(6, 10)],
        )
        # 全覆盖后不应留下零长度区间
        self.assertEqual(subtract_ranges([Range(0, 6)], [Range(0, 6)]), [])

    def test_overlap_closed(self):
        self.assertTrue(Range(4, 6).overlaps(Range(6, 8)))


class TestChain(unittest.TestCase):
    def setUp(self):
        self.lengths = {sid: s["length_m"] for sid, s in POLICY["segments"].items()}

    def test_forward_chain_mapping(self):
        chain = build_chain(["s1", "s2"], self.lengths)
        # H1 end_A 15~18m：s1 占 0~10，s2 正向 5~8
        self.assertEqual(map_distance_interval(chain, 15, 18), {"s2": [Range(5, 8)]})

    def test_reversed_chain_mapping(self):
        # H1 end_B 路径 -s2(0~12), -s1(12~22)；4~8m 落在 -s2
        chain = build_chain(["-s2", "-s1"], self.lengths)
        # 反向：本地坐标 = 12 - 距离
        self.assertEqual(map_distance_interval(chain, 4, 8), {"s2": [Range(4, 8)]})

    def test_h2_reversed_s2(self):
        chain = build_chain(["-s2"], self.lengths)
        # w3: 4~8 -> s2 正向 4~8
        self.assertEqual(map_distance_interval(chain, 4, 8), {"s2": [Range(4, 8)]})

    def test_cross_segment_window(self):
        chain = build_chain(["s1", "s2"], self.lengths)
        mapped = map_distance_interval(chain, 8, 14)
        self.assertEqual(mapped, {"s1": [Range(8, 10)], "s2": [Range(0, 4)]})


class TestTopology(unittest.TestCase):
    def test_slices(self):
        site = parse_policy(POLICY)
        s2 = site.segments["s2"]
        slices = {sl.area: sl.rng for sl in s2.slices()}
        self.assertEqual(slices, {"north": Range(0, 6), "middle": Range(6, 12)})

    def test_expected_lengths(self):
        site = parse_policy(POLICY)
        self.assertEqual(site.harnesses["H1"].expected_length("end_A"), 22)
        self.assertEqual(site.harnesses["H2"].expected_length("end_B"), 10)

    def test_bad_cuts_rejected(self):
        bad = {"segments": {"x": {"length_m": 5, "areas": ["a", "b"], "cuts_m": [9]}},
               "harnesses": {}, "dry_s": 1}
        with self.assertRaises(ValueError):
            parse_policy(bad)


if __name__ == "__main__":
    unittest.main()
