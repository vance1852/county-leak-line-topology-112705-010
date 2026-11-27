"""引擎规则测试：接线、连续性、湿区合并、缓存、隔离、干证据与迁书凭据。"""
import unittest

from storage.engine import Engine
from storage.geometry import Range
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


def run(events):
    engine = Engine(parse_policy(POLICY))
    for event in events:
        engine.ingest(event)
    return engine


def connect(seq, at, harness="H1", endpoints=("end_A", "end_B")):
    return {"seq": seq, "at": at, "device": "tech", "kind": "connect",
            "harness": harness, "endpoints": list(endpoints)}


def continuity(seq, at, endpoint, harness, length):
    return {"seq": seq, "at": at, "device": endpoint, "kind": "continuity",
            "harness": harness, "length_m": length}


def wet(seq, at, endpoint, harness, dist, wid, observed_at=None):
    event = {"seq": seq, "at": at, "device": endpoint, "kind": "wet",
             "harness": harness, "distance_m": dist, "id": wid}
    if observed_at is not None:
        event["observed_at"] = observed_at
    return event


def dry(seq, at, endpoint, harness, segment, within, window, did=None):
    event = {"seq": seq, "at": at, "device": endpoint, "kind": "dry",
             "harness": harness, "segment": segment, "within": within,
             "from": window[0], "until": window[1]}
    if did:
        event["id"] = did
    return event


def move(seq, at, zone, mid, stage):
    return {"seq": seq, "at": at, "device": "desk", "kind": "move_books",
            "zone": zone, "id": mid, "stage": stage}


def piece_map(engine):
    return {p["piece"]: p for p in engine.snapshot()["pieces"]}


class TestTrust(unittest.TestCase):
    def test_wet_without_continuity_is_rejected(self):
        # 只接线、没有连续性报告：湿点不可信
        engine = run([connect(1, 0), wet(2, 5, "end_A", "H1", [15, 18], "w")])
        self.assertEqual(engine.zones, [])
        self.assertTrue(any("不可信" in r.reason for r in engine.rejected))

    def test_wet_with_mismatched_continuity_is_rejected(self):
        engine = run([
            connect(1, 0),
            continuity(2, 1, "end_A", "H1", 20),  # 实际应 22
            wet(3, 5, "end_A", "H1", [15, 18], "w"),
        ])
        self.assertEqual(engine.zones, [])
        self.assertIn("不符", engine.rejected[0].reason)

    def test_wet_when_endpoint_not_connected_is_rejected(self):
        engine = run([
            connect(1, 0, endpoints=("end_A",)),
            continuity(2, 1, "end_B", "H1", 22),
            wet(3, 5, "end_B", "H1", [4, 8], "w"),
        ])
        self.assertEqual(engine.zones, [])

    def test_wet_out_of_reach_rejected(self):
        engine = run([
            connect(1, 0),
            continuity(2, 1, "end_A", "H1", 22),
            wet(3, 5, "end_A", "H1", [20, 25], "w"),
        ])
        self.assertEqual(engine.zones, [])
        self.assertIn("超出", engine.rejected[0].reason)


class TestWetInterpretation(unittest.TestCase):
    def setUp(self):
        self.base = [
            connect(1, 0),
            continuity(2, 1, "end_A", "H1", 22),
            continuity(3, 1, "end_B", "H1", 22),
        ]

    def test_two_endpoints_same_physical_spot(self):
        engine = run([
            *self.base,
            wet(4, 7, "end_A", "H1", [15, 18], "w1"),
            wet(5, 8, "end_B", "H1", [4, 8], "w2"),
        ])
        self.assertEqual(len(engine.zones), 1)
        zone = engine.zones[0]
        self.assertEqual(zone.ranges, {"s2": [Range(4, 8)]})
        sources = {(e.harness, e.endpoint) for e in zone.evidence}
        self.assertEqual(len(sources), 2)

    def test_distinct_spots_remain_separate_zones(self):
        # 两个互不重叠的湿点：s1 与 s2 远端
        engine = run([
            *self.base,
            wet(4, 7, "end_A", "H1", [2, 3], "w1"),       # s1 2~3
            wet(5, 8, "end_A", "H1", [18, 19], "w2"),     # s2 8~9
        ])
        self.assertEqual(len(engine.zones), 2)

    def test_cached_replay_uses_original_wiring(self):
        # 缓存事件的来源端仍是原接线的 H1/end_A（换线前缓存，换线后才回放出来），
        # observed_at 指向原时刻，必须按 H1 原接线解释并并入原湿区
        engine = run([
            *self.base,
            wet(4, 7, "end_A", "H1", [15, 18], "w1"),
            {"seq": 5, "at": 12, "device": "tech", "kind": "connect",
             "harness": "H2", "endpoints": ["end_A", "end_B"]},
            continuity(6, 13, "end_A", "H2", 12),
            wet(7, 17, "end_A", "H1", [14, 18], "w1-copy", observed_at=7),
        ])
        self.assertEqual(len(engine.zones), 1)
        cached = [e for e in engine.zones[0].evidence if e.cached]
        self.assertEqual(len(cached), 1)
        # 按 t=7 的 H1 接线（s1+s2，正向）-> s2[4,8]
        self.assertEqual(cached[0].ranges["s2"], [Range(4, 8)])

    def test_cache_with_no_historical_wiring_is_rejected(self):
        # 缓存指向接线之前的时刻：不能凭空解释
        engine = run([
            connect(1, 10, harness="H2", endpoints=("end_A", "end_B")),
            continuity(2, 13, "end_A", "H2", 12),
            wet(3, 17, "end_A", "H2", [4, 8], "stale", observed_at=7),
        ])
        self.assertEqual(engine.zones, [])
        self.assertTrue(any("未接线" in r.reason for r in engine.rejected))

    def test_same_distance_after_rewire_does_not_replace_zone(self):
        # 同距离 [4,8] 在不同接线的 harness 上是再次确认，不产生替换/新工单
        engine = run([
            *self.base,
            wet(4, 7, "end_B", "H1", [4, 8], "w2"),
            {"seq": 5, "at": 12, "device": "tech", "kind": "connect",
             "harness": "H2", "endpoints": ["end_A", "end_B"]},
            continuity(6, 13, "end_A", "H2", 12),
            wet(7, 16, "end_A", "H2", [4, 8], "w3"),
        ])
        self.assertEqual(len(engine.zones), 1)
        self.assertEqual(len(engine.zones[0].evidence), 2)

    def test_duplicate_evidence_id_rejected(self):
        engine = run([
            *self.base,
            wet(4, 7, "end_A", "H1", [15, 18], "w1"),
            wet(5, 8, "end_A", "H1", [15, 18], "w1"),
        ])
        self.assertTrue(any("重复" in r.reason for r in engine.rejected))


class TestIsolationAndCoverage(unittest.TestCase):
    def test_isolated_segment_never_inferred_dry(self):
        engine = run([
            connect(1, 0),
            continuity(2, 1, "end_A", "H1", 22),
            {"seq": 3, "at": 9, "device": "tech", "kind": "isolated",
             "segment": "s1", "harness": "H1"},
        ])
        pieces = piece_map(engine)
        self.assertEqual(pieces["s1:north"]["status"], "blocked")

    def test_zero_alarm_without_coverage_is_unknown(self):
        # s3 从未接线：零告警也不能说安全
        engine = run([connect(1, 0)])
        pieces = piece_map(engine)
        self.assertEqual(pieces["s3:south"]["status"], "unknown")
        self.assertFalse(pieces["s3:south"]["covered"])

    def test_covered_but_no_dry_evidence_is_monitored(self):
        engine = run([
            connect(1, 0, harness="H2", endpoints=("end_B",)),
            continuity(2, 1, "end_B", "H2", 10),
        ])
        pieces = piece_map(engine)
        self.assertEqual(pieces["s3:south"]["status"], "open_monitored")


class TestDryAndMoves(unittest.TestCase):
    def _wet_north_middle(self):
        return [
            connect(1, 0),
            continuity(2, 1, "end_A", "H1", 22),
            continuity(3, 1, "end_B", "H1", 22),
            wet(4, 7, "end_A", "H1", [15, 18], "w1"),
            wet(5, 8, "end_B", "H1", [4, 8], "w2"),
        ]

    def test_dry_window_shorter_than_policy_invalid(self):
        engine = run([
            *self._wet_north_middle(),
            {"seq": 6, "at": 12, "device": "tech", "kind": "connect",
             "harness": "H2", "endpoints": ["end_A", "end_B"]},
            continuity(7, 13, "end_A", "H2", 12),
            dry(8, 40, "end_A", "H2", "s2", [0, 6], (20, 40)),  # 仅 20s < 30
        ])
        self.assertFalse(engine.dry_evidence[-1].valid)

    def test_received_move_does_not_clear_isolation(self):
        engine = run([
            *self._wet_north_middle(),
            move(6, 9, "middle", "mv", "received"),
        ])
        pieces = piece_map(engine)
        self.assertEqual(pieces["s2:middle"]["status"], "closed")
        self.assertTrue(pieces["s2:middle"]["blockers"])

    def test_done_move_but_old_dry_window_does_not_clear(self):
        # 干证据窗口起点早于迁书 done：旧观察不能为清出后的地面背书
        engine = run([
            *self._wet_north_middle(),
            {"seq": 6, "at": 12, "device": "tech", "kind": "connect",
             "harness": "H2", "endpoints": ["end_A", "end_B"]},
            continuity(7, 13, "end_A", "H2", 12),
            move(8, 30, "middle", "mv", "done"),
            dry(9, 29, "end_A", "H2", "s2", [6, 12], (0, 29), "d-old"),
        ])
        pieces = piece_map(engine)
        self.assertEqual(pieces["s2:middle"]["status"], "closed")
        self.assertTrue(
            any("新干燥观察" in b for b in pieces["s2:middle"]["blockers"])
        )

    def test_done_move_plus_fresh_long_dry_clears_piece(self):
        engine = run([
            *self._wet_north_middle(),
            {"seq": 6, "at": 12, "device": "tech", "kind": "connect",
             "harness": "H2", "endpoints": ["end_A", "end_B"]},
            continuity(7, 13, "end_A", "H2", 12),
            move(8, 22, "north", "mv-1", "done"),
            dry(9, 57, "end_A", "H2", "s2", [0, 6], (23, 57), "d-north"),
        ])
        pieces = piece_map(engine)
        self.assertEqual(pieces["s2:north"]["status"], "open_verified")
        self.assertEqual(pieces["s2:north"]["wet_remaining_m"], [])

    def test_dry_on_unreachable_segment_rejected(self):
        engine = run([
            connect(1, 0),
            continuity(2, 1, "end_A", "H2", 12),
            # H2 end_A 是 -s2，报 s3 不可达
            dry(3, 50, "end_A", "H2", "s3", [0, 10], (10, 50)),
        ])
        self.assertFalse(engine.dry_evidence[-1].valid)
        self.assertIn("不可达", engine.dry_evidence[-1].reason)

    def test_dry_unknown_harness_rejected(self):
        engine = run([
            dry(1, 50, "end_A", "HX", "s3", [0, 10], (10, 50)),
        ])
        self.assertFalse(engine.dry_evidence[-1].valid)
        self.assertEqual(engine.dry_evidence[-1].reason, "未知探测带")

    def test_later_wet_reinstates_risk_on_dry_piece(self):
        events = [
            *self._wet_north_middle(),
            {"seq": 6, "at": 12, "device": "tech", "kind": "connect",
             "harness": "H2", "endpoints": ["end_A", "end_B"]},
            continuity(7, 13, "end_A", "H2", 12),
            move(8, 22, "north", "mv-1", "done"),
            dry(9, 57, "end_A", "H2", "s2", [0, 6], (23, 57), "d"),
        ]
        engine = run(events)
        self.assertEqual(piece_map(engine)["s2:north"]["status"], "open_verified")
        # H2 end_A 路径 -s2：距离 8~9 -> s2 正向 3~4，落在已复开的 north 片
        engine.ingest(wet(20, 60, "end_A", "H2", [8, 9], "w-new"))
        north = piece_map(engine)["s2:north"]
        self.assertEqual(north["status"], "closed")
        self.assertTrue(any(r == [3, 4] for r in north["wet_remaining_m"]))


class TestCrossAreaWetZone(unittest.TestCase):
    def test_zone_spanning_two_areas_reports_credentials(self):
        engine = run([
            connect(1, 0),
            continuity(2, 1, "end_A", "H1", 22),
            continuity(3, 1, "end_B", "H1", 22),
            wet(4, 7, "end_A", "H1", [15, 18], "w1"),
            wet(5, 8, "end_B", "H1", [4, 8], "w2"),
        ])
        pieces = piece_map(engine)
        north, middle = pieces["s2:north"], pieces["s2:middle"]
        self.assertEqual(north["wet_m"], [[4, 6]])
        self.assertEqual(middle["wet_m"], [[6, 8]])
        # 两区都还缺迁书凭据
        self.assertTrue(any("迁书" in b for b in north["blockers"]))
        self.assertTrue(any("迁书" in b for b in middle["blockers"]))


if __name__ == "__main__":
    unittest.main()
