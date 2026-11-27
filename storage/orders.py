"""工单：把已确认湿区组织成可查询的处置单。

工单按湿区首次确认的顺序编号，记录：
- 物理线段与正向量区间、跨哪些存放区；
- 多端/多次证据（含缓存回放）与共同一处的佐证；
- 每个存放区片的可继续性与还缺的定位/迁书凭据；
- 实际处置进度（迁书、隔离、干燥复测、复开）。
"""
from __future__ import annotations

from .engine import Engine

STATUS_LABEL = {
    "open_verified": "可开放（有干燥实测）",
    "open_monitored": "可开放（仅连续覆盖监视，无干证据）",
    "closed": "隔离中（仍有未解除湿风险）",
    "blocked": "施工隔离（无法推断干燥）",
    "unknown": "覆盖不足（零告警不等于安全）",
}


class WorkOrderService:
    def __init__(self, engine: Engine):
        self.engine = engine

    def build_orders(self) -> list[dict]:
        snap = self.engine.snapshot()
        pieces_by_seg: dict[str, list[dict]] = {}
        for piece in snap["pieces"]:
            pieces_by_seg.setdefault(piece["segment"], []).append(piece)
        orders = []
        for zone in snap["zones"]:
            order_id = f"WO-{zone['zone_id']}"
            affected_areas = self._affected_areas(zone, pieces_by_seg)
            orders.append(
                {
                    "order_id": order_id,
                    "zone_id": zone["zone_id"],
                    "first_confirmed_at": zone["first_at"],
                    "physical_segments": [
                        {
                            "segment": seg,
                            "wet_m": ranges,
                        }
                        for seg, ranges in sorted(zone["ranges"].items())
                    ],
                    "evidence": zone["evidence"],
                    "corroboration": self._corroboration(zone),
                    "areas": affected_areas,
                    "progress": self._progress(zone, snap),
                    "residual_wet": self._residual(zone, pieces_by_seg),
                }
            )
        return orders

    def find_order(self, order_id: str) -> dict | None:
        for order in self.build_orders():
            if order["order_id"] == order_id:
                return order
        return None

    def _affected_areas(self, zone: dict, pieces_by_seg: dict[str, list[dict]]) -> list[dict]:
        rows = []
        for seg, ranges in sorted(zone["ranges"].items()):
            for piece in pieces_by_seg[seg]:
                part = []
                for r in ranges:
                    from .geometry import Range

                    hit = Range(*r).intersection(Range(*piece["bounds_m"]))
                    if hit:
                        part.append(hit.as_list())
                if not part:
                    continue
                rows.append(
                    {
                        "piece": piece["piece"],
                        "area": piece["area"],
                        "segment": seg,
                        "wet_part_m": part,
                        "status": piece["status"],
                        "status_label": STATUS_LABEL[piece["status"]],
                        "move_stage": piece["move_stage"],
                        "blockers": piece["blockers"],
                        "can_continue": piece["status"].startswith("open"),
                        "missing_credentials": piece["blockers"],
                    }
                )
        return rows

    def _corroboration(self, zone: dict) -> dict:
        """两端看到的是共同一处还是各自一处。"""
        endpoints = {(e["harness"], e["endpoint"]) for e in zone["evidence"]}
        cached = [e["id"] for e in zone["evidence"] if e["cached"]]
        return {
            "distinct_sources": sorted(f"{h}:{ep}" for h, ep in endpoints),
            "source_count": len(endpoints),
            "same_physical_spot": len(endpoints) >= 2,
            "cached_replays": cached,
            "note": (
                "多端可信区间在同一线段正向量上重叠，判为共同一处"
                if len(endpoints) >= 2
                else "仅有单一来源，暂无对端佐证"
            ),
        }

    def _progress(self, zone: dict, snap: dict) -> dict:
        segs = set(zone["ranges"])
        # 施工隔离是全局施工状态：只要隔离线段与湿区可达性相关就列出，
        # 同时完整保留全部隔离线段，避免“失联被当成已干燥”
        isolated = sorted(set(snap["isolated"]))
        moves = [
            {
                "area": m.area,
                "id": m.move_id,
                "stage": m.stage,
                "at": m.at,
            }
            for m in self.engine.moves
            if any(
                area == m.area
                for seg in segs
                for area in self.engine.policy.segments[seg].areas
            )
        ]
        # 干证据按全局保留（含其他线段的复测），标注是否落在本湿区线段上
        dry = []
        for d in self.engine.dry_evidence:
            item = d.to_dict()
            item["on_zone_segment"] = d.segment in segs
            dry.append(item)
        return {
            "isolated_segments": isolated,
            "moves": moves,
            "dry_evidence": dry,
            "rejected_events": snap["rejected"],
        }

    def _residual(self, zone: dict, pieces_by_seg: dict[str, list[dict]]) -> list[dict]:
        out = []
        for seg, ranges in sorted(zone["ranges"].items()):
            for piece in pieces_by_seg[seg]:
                if piece["wet_remaining_m"]:
                    out.append(
                        {
                            "piece": piece["piece"],
                            "residual_m": piece["wet_remaining_m"],
                            "blockers": piece["blockers"],
                        }
                    )
        return out
