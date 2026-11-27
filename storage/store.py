"""本地保管：多库区站点、摄入的观测、检查轮次约定。

状态文件是普通 JSON，写入用临时文件替换，避免半写损坏。
事件摄入后按 seq 去重并整体重放引擎，保证结论只来自资料。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .engine import Engine
from .orders import WorkOrderService
from .topology import parse_policy

DEFAULT_STORE = Path.home() / ".storage_keeper" / "state.json"


class Store:
    def __init__(self, path: str | Path = DEFAULT_STORE):
        self.path = Path(path)
        self.data: dict = {"sites": {}}
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            self.data.setdefault("sites", {})

    # ------------------------------------------------------------------ #
    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, self.path)

    def site_names(self) -> list[str]:
        return sorted(self.data["sites"])

    def onboard(self, name: str, policy: dict, events: list[dict] | None = None) -> None:
        """接入新库区：登记合成房间/线段资料，可同时带入首批观测。"""
        parse_policy(policy)  # 先校验，失败不落库
        site = self.data["sites"].setdefault(
            name, {"policy": policy, "events": [], "rounds": {}}
        )
        site["policy"] = policy
        if events:
            self.ingest(name, events)

    def _site(self, name: str) -> dict:
        if name not in self.data["sites"]:
            raise KeyError(f"未接入的库区：{name}（可用 site list 查看）")
        return self.data["sites"][name]

    def ingest(self, name: str, events: list[dict]) -> int:
        site = self._site(name)
        known = {e["seq"] for e in site["events"]}
        added = 0
        for event in events:
            if event["seq"] in known:
                continue
            site["events"].append(event)
            known.add(event["seq"])
            added += 1
        site["events"].sort(key=lambda e: e["seq"])
        return added

    def set_round(self, name: str, round_name: str, interval_s: float) -> None:
        site = self._site(name)
        if interval_s <= 0:
            raise ValueError("轮次间隔必须为正")
        site["rounds"][round_name] = float(interval_s)

    # ------------------------------------------------------------------ #
    def build_engine(self, name: str) -> Engine:
        site = self._site(name)
        engine = Engine(parse_policy(site["policy"]))
        for event in site["events"]:
            engine.ingest(event)
        return engine

    def analyze(self, name: str) -> dict:
        engine = self.build_engine(name)
        service = WorkOrderService(engine)
        snap = engine.snapshot()
        return {
            "site": name,
            "rounds": dict(self._site(name)["rounds"]),
            "snapshot": snap,
            "orders": service.build_orders(),
            "areas": self._area_view(snap),
        }

    def find_order(self, name: str, order_id: str) -> dict | None:
        return WorkOrderService(self.build_engine(name)).find_order(order_id)

    @staticmethod
    def _area_view(snap: dict) -> list[dict]:
        from .orders import STATUS_LABEL

        rows = []
        for piece in snap["pieces"]:
            rows.append(
                {
                    "area": piece["area"],
                    "piece": piece["piece"],
                    "status": piece["status"],
                    "status_label": STATUS_LABEL[piece["status"]],
                    "covered": piece["covered"],
                    "wet_remaining_m": piece["wet_remaining_m"],
                    "move_stage": piece["move_stage"],
                    "blockers": piece["blockers"],
                }
            )
        return rows
