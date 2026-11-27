"""工单服务、本地存储与回环 HTTP 集成测试。"""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from bench import read_policy, read_rows, serve
from storage.client import DeviceClient, load_ndjson
from storage.orders import WorkOrderService
from storage.store import Store
from storage.topology import parse_policy
from storage.engine import Engine

ROOT = Path(__file__).resolve().parent.parent


def build_scene_engine():
    engine = Engine(parse_policy(read_policy()))
    for event in read_rows():
        engine.ingest(event)
    return engine


class TestWorkOrders(unittest.TestCase):
    def setUp(self):
        self.engine = build_scene_engine()
        self.orders = WorkOrderService(self.engine).build_orders()

    def test_single_order_for_shared_spot(self):
        self.assertEqual(len(self.orders), 1)
        order = self.orders[0]
        self.assertEqual(order["order_id"], "WO-Z001")
        self.assertEqual(order["physical_segments"][0]["segment"], "s2")
        self.assertTrue(order["corroboration"]["same_physical_spot"])
        self.assertEqual(len(order["corroboration"]["distinct_sources"]), 3)

    def test_cross_area_credentials(self):
        order = self.orders[0]
        by_piece = {a["piece"]: a for a in order["areas"]}
        north = by_piece["s2:north"]
        middle = by_piece["s2:middle"]
        # north 已复开，middle 仍隔离并列出缺失凭据
        self.assertTrue(north["can_continue"])
        self.assertFalse(middle["can_continue"])
        self.assertTrue(any("received" in b for b in middle["missing_credentials"]))
        self.assertEqual(middle["wet_part_m"], [[6, 8]])

    def test_residual_risk_and_progress(self):
        order = self.orders[0]
        residual = {r["piece"]: r for r in order["residual_wet"]}
        self.assertIn("s2:middle", residual)
        self.assertNotIn("s2:north", residual)
        # s1 施工隔离应出现在进度里
        self.assertIn("s1", order["progress"]["isolated_segments"])
        # s3 的干证据是全局复测，仍保留在工单进度中
        dry_segs = {d["segment"] for d in order["progress"]["dry_evidence"]}
        self.assertEqual(dry_segs, {"s2", "s3"})

    def test_find_unknown_order(self):
        self.assertIsNone(WorkOrderService(self.engine).find_order("WO-Z999"))


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state.json"
        self.store = Store(self.state)

    def tearDown(self):
        self.tmp.cleanup()

    def test_onboard_ingest_dedup_and_analyze(self):
        self.store.onboard("demo", read_policy(), read_rows())
        self.store.save()
        # 重新打开：持久化可读回
        again = Store(self.state)
        added = again.ingest("demo", read_rows())  # 同 seq 全部去重
        self.assertEqual(added, 0)
        result = again.analyze("demo")
        self.assertEqual(len(result["orders"]), 1)
        statuses = {p["piece"]: p["status"] for p in result["snapshot"]["pieces"]}
        self.assertEqual(statuses["s1:north"], "blocked")
        self.assertEqual(statuses["s2:north"], "open_verified")
        self.assertEqual(statuses["s2:middle"], "closed")
        self.assertEqual(statuses["s3:south"], "open_verified")

    def test_round_and_unknown_site(self):
        self.store.onboard("demo", read_policy())
        self.store.set_round("demo", "night", 1800)
        self.store.save()
        self.assertEqual(Store(self.state).analyze("demo")["rounds"], {"night": 1800.0})
        with self.assertRaises(KeyError):
            Store(self.state).analyze("nope")
        with self.assertRaises(ValueError):
            self.store.set_round("demo", "bad", 0)

    def test_onboard_rejects_bad_policy(self):
        bad_policy = {
            "segments": {"x": {"length_m": 4, "areas": ["a", "b"], "cuts_m": [9]}},
            "harnesses": {},
            "dry_s": 1,
        }
        with self.assertRaises(ValueError):
            self.store.onboard("bad", bad_policy)

    def test_second_site_isolation(self):
        other_policy = {
            "segments": {"x": {"length_m": 4, "areas": ["a"]}},
            "harnesses": {"HX": {"end_A": ["x"], "end_B": ["-x"]}},
            "dry_s": 5,
        }
        self.store.onboard("demo", read_policy(), read_rows())
        self.store.onboard("other", other_policy)
        self.store.save()
        names = Store(self.state).site_names()
        self.assertEqual(names, ["demo", "other"])


class TestNdjsonLoader(unittest.TestCase):
    def test_loader_and_gap_detection(self):
        rows = load_ndjson(ROOT / "observations.ndjson")
        self.assertEqual(len(rows), 16)
        with tempfile.NamedTemporaryFile("w", suffix=".ndjson", delete=False) as f:
            f.write(json.dumps({"seq": 2, "kind": "x", "device": "d"}) + "\n")
            path = f.name
        with self.assertRaises(ValueError):
            load_ndjson(path)


class TestHttpIntegration(unittest.TestCase):
    def test_client_against_bench(self):
        rows = read_rows()
        with serve(rows, 0) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                client = DeviceClient(base)
                self.assertEqual(client.fetch_policy(), read_policy())
                events = client.fetch_all()
                self.assertEqual(events, rows)
                receipt = client.send_intent("end_A", "intent-1", "probe")
                self.assertEqual(receipt["receipt"], "transport")
            finally:
                server.shutdown()
                worker.join()

    def test_store_ingest_over_http(self):
        rows = read_rows()
        with serve(rows, 0) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            base = f"http://127.0.0.1:{server.server_port}"
            tmp = tempfile.TemporaryDirectory()
            try:
                store = Store(Path(tmp.name) / "s.json")
                store.onboard("live", read_policy())
                added = store.ingest("live", DeviceClient(base).fetch_all())
                self.assertEqual(added, 16)
                self.assertEqual(len(store.analyze("live")["orders"]), 1)
            finally:
                server.shutdown()
                worker.join()
                tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
