"""事件解释引擎：把原始设备观测还原为物理线段状态。

设计要点（对应资料协议约定）：
- 距离只在 harness 已接线、该端连续性与端路径物理长度吻合时才可信；
- 湿点距离区间按端路径逐段换算到线段正向量，多端可信区间重叠即共同一处；
- 带 observed_at 的是旧缓存回放，按原接线时刻解释，只并入既有湿区，不替换湿区；
- isolated 是施工隔开，隔离范围内不能推断干；失联/零告警不等于干燥或覆盖足够；
- dry 只证明探头实际给出的线段区间与时间窗，窗口须达到 dry_s；
- 湿风险解除还要看迁书 done 之后的新干燥观察；received 不算数。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .geometry import Range, map_distance_interval, merge_ranges, subtract_ranges
from .topology import SitePolicy

TOL = 1e-9


@dataclass
class WetEvidence:
    id: str
    harness: str
    endpoint: str
    observed_at: float
    received_at: float
    cached: bool
    ranges: dict[str, list[Range]]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "harness": self.harness,
            "endpoint": self.endpoint,
            "observed_at": self.observed_at,
            "received_at": self.received_at,
            "cached": self.cached,
            "ranges": {seg: [r.as_list() for r in rs] for seg, rs in self.ranges.items()},
        }


@dataclass
class WetZone:
    zone_id: str
    ranges: dict[str, list[Range]]
    evidence: list[WetEvidence] = field(default_factory=list)
    first_at: float = 0.0

    @property
    def segments(self) -> tuple[str, ...]:
        return tuple(sorted(self.ranges))

    def overlaps(self, other: "WetZone") -> bool:
        for seg, ranges in self.ranges.items():
            for rng in ranges:
                for other_rng in other.ranges.get(seg, ()):
                    if rng.overlaps(other_rng):
                        return True
        return False

    def merge(self, other: "WetZone") -> None:
        for seg, ranges in other.ranges.items():
            self.ranges[seg] = merge_ranges([*self.ranges.get(seg, []), *ranges])
        self.evidence.extend(other.evidence)
        self.first_at = min(self.first_at, other.first_at)

    def to_dict(self) -> dict:
        return {
            "zone_id": self.zone_id,
            "first_at": self.first_at,
            "ranges": {seg: [r.as_list() for r in rs] for seg, rs in self.ranges.items()},
            "evidence": [e.to_dict() for e in self.evidence],
        }


@dataclass
class DryEvidence:
    id: str
    harness: str
    endpoint: str
    segment: str
    ranges: list[Range]
    window_from: float
    window_until: float
    at: float
    valid: bool
    reason: str = ""

    @property
    def window_length(self) -> float:
        return self.window_until - self.window_from

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ranges"] = [r.as_list() for r in self.ranges]
        d.pop("reason", None)
        d["note"] = self.reason
        return d


@dataclass
class RejectedEvent:
    seq: int
    kind: str
    reason: str
    raw: dict

    def to_dict(self) -> dict:
        return {"seq": self.seq, "kind": self.kind, "reason": self.reason, "event": self.raw}


@dataclass
class MoveRecord:
    area: str
    move_id: str
    stage: str
    at: float


class Engine:
    def __init__(self, policy: SitePolicy):
        self.policy = policy
        # harness -> 接线历史（按时间），缓存回放要回到 observed_at 时刻的接线
        self.connection_history: dict[str, list[dict]] = {}
        # (harness, endpoint) -> 连续性报告历史
        self.continuity_history: dict[tuple[str, str], list[dict]] = {}
        self.isolated: set[str] = set()
        self.zones: list[WetZone] = []
        self.dry_evidence: list[DryEvidence] = []
        self.rejected: list[RejectedEvent] = []
        self.moves: list[MoveRecord] = []
        self.zone_seq = 0
        self.evidence_ids: set[str] = set()
        self.last_at = 0.0

    # ------------------------------------------------------------------ #
    # 接线与覆盖
    # ------------------------------------------------------------------ #
    def _active_endpoints(self, harness: str, at: float) -> set[str]:
        history = self.connection_history.get(harness)
        if not history:
            return set()
        current = None
        for conn in history:
            if conn["at"] <= at + TOL:
                current = conn
            else:
                break
        return set(current["endpoints"]) if current else set()

    def _continuity_ok(self, harness: str, endpoint: str, at: float) -> tuple[bool, str]:
        if endpoint not in self._active_endpoints(harness, at):
            return False, "该端在观测时刻未接线"
        history = self.continuity_history.get((harness, endpoint), [])
        report = None
        for item in history:
            if item["at"] <= at + TOL:
                report = item
            else:
                break
        if report is None:
            return False, "缺少观测时刻之前的连续性报告"
        expected = self.policy.harnesses[harness].expected_length(endpoint)
        if abs(report["length_m"] - expected) > TOL:
            return False, (
                f"连续性 {report['length_m']}m 与端路径可达长度 {expected:g}m 不符"
            )
        return True, ""

    def covered_segments(self) -> dict[str, dict]:
        """当前（最后已知接线状态下）可信覆盖到的线段及来源端。"""
        cover: dict[str, dict] = {}
        for harness, history in self.connection_history.items():
            if not history:
                continue
            conn = history[-1]
            h = self.policy.harnesses[harness]
            for endpoint in conn["endpoints"]:
                ok, _ = self._continuity_ok(harness, endpoint, self.last_at + TOL)
                if not ok:
                    continue
                for item in h.chains[endpoint]:
                    cover.setdefault(item.segment, {"harness": harness, "endpoint": endpoint})
        return cover

    # ------------------------------------------------------------------ #
    # 事件入口
    # ------------------------------------------------------------------ #
    def ingest(self, event: dict) -> None:
        seq = event["seq"]
        kind = event["kind"]
        at = float(event["at"])
        self.last_at = max(self.last_at, at)
        handler = {
            "connect": self._on_connect,
            "continuity": self._on_continuity,
            "wet": self._on_wet,
            "dry": self._on_dry,
            "isolated": self._on_isolated,
            "move_books": self._on_move,
        }.get(kind)
        if handler is None:
            self.rejected.append(RejectedEvent(seq, kind, "未知观测类型", event))
            return
        handler(event)

    def _on_connect(self, event: dict) -> None:
        harness = event["harness"]
        if harness not in self.policy.harnesses:
            self.rejected.append(RejectedEvent(event["seq"], "connect", "未知探测带", event))
            return
        endpoints = set(event["endpoints"])
        unknown = endpoints - set(self.policy.harnesses[harness].chains)
        if unknown:
            self.rejected.append(
                RejectedEvent(event["seq"], "connect", f"未知端头 {sorted(unknown)}", event)
            )
            return
        self.connection_history.setdefault(harness, []).append(
            {"at": float(event["at"]), "endpoints": sorted(endpoints)}
        )

    def _on_continuity(self, event: dict) -> None:
        key = (event["harness"], event["device"])
        if event["harness"] not in self.policy.harnesses:
            self.rejected.append(RejectedEvent(event["seq"], "continuity", "未知探测带", event))
            return
        if event["device"] not in self.policy.harnesses[event["harness"]].chains:
            self.rejected.append(RejectedEvent(event["seq"], "continuity", "未知端头", event))
            return
        self.continuity_history.setdefault(key, []).append(
            {"at": float(event["at"]), "length_m": float(event["length_m"])}
        )

    def _on_wet(self, event: dict) -> None:
        ev_id = event["id"]
        if ev_id in self.evidence_ids:
            self.rejected.append(RejectedEvent(event["seq"], "wet", f"重复证据 {ev_id}", event))
            return
        harness, endpoint = event["harness"], event["device"]
        cached = "observed_at" in event
        # 缓存湿点按原接线时刻解释；实时湿点按接收时刻解释
        interpret_at = float(event["observed_at"]) if cached else float(event["at"])
        ok, reason = self._continuity_ok(harness, endpoint, interpret_at)
        if not ok:
            self.rejected.append(
                RejectedEvent(event["seq"], "wet", f"湿点不可信：{reason}", event)
            )
            return
        lo, hi = event["distance_m"]
        chain = self.policy.harnesses[harness].chains[endpoint]
        total = chain[-1].end_m
        if lo < -TOL or hi > total + TOL:
            self.rejected.append(
                RejectedEvent(event["seq"], "wet", "湿点距离超出可达线段", event)
            )
            return
        ranges = map_distance_interval(chain, max(lo, 0.0), min(hi, total))
        evidence = WetEvidence(
            id=ev_id,
            harness=harness,
            endpoint=endpoint,
            observed_at=interpret_at,
            received_at=float(event["at"]),
            cached=cached,
            ranges=ranges,
        )
        self.evidence_ids.add(ev_id)
        self._absorb_wet(evidence)

    def _absorb_wet(self, evidence: WetEvidence) -> None:
        incoming = WetZone(
            zone_id="",
            ranges={seg: list(ranges) for seg, ranges in evidence.ranges.items()},
            evidence=[evidence],
            first_at=evidence.observed_at,
        )
        # 闭包合并：并入已有湿区后，扩大的范围可能又连上其他湿区，反复直到稳定
        while True:
            target = next(
                (z for z in self.zones if z is not incoming and z.overlaps(incoming)),
                None,
            )
            if target is None:
                break
            target.merge(incoming)
            self.zones = [z for z in self.zones if z is target or not target.overlaps(z)]
            incoming = target
        if not any(z is incoming for z in self.zones):
            self.zone_seq += 1
            incoming.zone_id = f"Z{self.zone_seq:03d}"
            self.zones.append(incoming)

    def _on_dry(self, event: dict) -> None:
        harness, endpoint, segment = event["harness"], event["device"], event["segment"]
        ev_id = event.get("id", f"dry-{event['seq']}")
        within = Range(*event["within"])
        seg = self.policy.segments.get(segment)
        reason = ""
        valid = True
        if seg is None:
            valid, reason = False, "未知线段"
        elif within.lo < -TOL or within.hi > seg.length_m + TOL:
            valid, reason = False, "干证据区间超出线段范围"
        else:
            harness_obj = self.policy.harnesses.get(harness)
            if harness_obj is None:
                valid, reason = False, "未知探测带"
            else:
                chain = harness_obj.chains.get(endpoint)
                if chain is None:
                    valid, reason = False, "端头不属于该探测带"
                elif not any(item.segment == segment for item in chain):
                    valid, reason = False, "该端路径不可达此线段"
                else:
                    ok, why = self._continuity_ok(harness, endpoint, float(event["at"]))
                    if not ok:
                        valid, reason = False, f"干证据不可信：{why}"
                    elif float(event["until"]) - float(event["from"]) + TOL < self.policy.dry_s:
                        valid, reason = False, (
                            f"干燥观察窗不足 {self.policy.dry_s:g}s"
                        )
        evidence = DryEvidence(
            id=ev_id,
            harness=harness,
            endpoint=endpoint,
            segment=segment,
            ranges=[Range(max(within.lo, 0.0), min(within.hi, seg.length_m))] if seg else [within],
            window_from=float(event["from"]),
            window_until=float(event["until"]),
            at=float(event["at"]),
            valid=valid,
            reason=reason or "合格",
        )
        self.dry_evidence.append(evidence)

    def _on_isolated(self, event: dict) -> None:
        segment = event["segment"]
        if segment not in self.policy.segments:
            self.rejected.append(
                RejectedEvent(event["seq"], "isolated", "未知线段", event)
            )
            return
        self.isolated.add(segment)

    def _on_move(self, event: dict) -> None:
        self.moves.append(
            MoveRecord(
                area=event["zone"],
                move_id=event["id"],
                stage=event["stage"],
                at=float(event["at"]),
            )
        )

    # ------------------------------------------------------------------ #
    # 迁书与干证据判定
    # ------------------------------------------------------------------ #
    def move_state(self, area: str) -> dict:
        records = [m for m in self.moves if m.area == area]
        if not records:
            return {"stage": "none", "done_at": None, "received": False, "records": []}
        latest = records[-1]
        done = [m for m in records if m.stage == "done"]
        return {
            "stage": latest.stage,
            "done_at": done[-1].at if done else None,
            "received": any(m.stage == "received" for m in records),
            "records": records,
        }

    def _later_wet_hits(self, segment: str, rng: Range, after: float) -> list[Range]:
        """返回时间晚于 after、且物理上与 rng 相交的湿证据区间。"""
        hits: list[Range] = []
        for zone in self.zones:
            for evidence in zone.evidence:
                if evidence.observed_at <= after + TOL:
                    continue
                for wr in evidence.ranges.get(segment, ()):
                    if wr.overlaps(rng):
                        hit = wr.intersection(rng)
                        if hit and hit.length > TOL:
                            hits.append(hit)
        return merge_ranges(hits)

    def valid_dry_ranges(
        self, segment: str, after: float | None = None, as_of: float | None = None
    ) -> list[Range]:
        """合格且未被后续湿点推翻的干区间。

        - after：只保留观察窗起点 >= after 的证据（用于迁书 done 后的新观察）；
        - 干证据只证明到 window_until；其后该范围内若出现新湿点，相应部分失效。
        """
        as_of = self.last_at if as_of is None else as_of
        ranges: list[Range] = []
        for ev in self.dry_evidence:
            if not ev.valid or ev.segment != segment:
                continue
            if after is not None and ev.window_from + TOL < after:
                continue
            if ev.window_until > as_of + TOL:
                continue
            for rng in ev.ranges:
                # 观察窗结束之后出现的湿点，把干结论从对应子区间上撤销
                spoiled = self._later_wet_hits(segment, rng, ev.window_until)
                ranges.extend(subtract_ranges([rng], spoiled))
        return merge_ranges(ranges)

    def clearance_blockers(self, segment: str, area: str, wet: list[Range]) -> list[str]:
        """湿区片要解除隔离还缺哪些凭据。"""
        blockers: list[str] = []
        if segment in self.isolated:
            blockers.append("线段施工隔离中，隔离范围内无法推断干燥")
        move = self.move_state(area)
        if move["stage"] == "none":
            blockers.append("缺少迁书工单（无 received/done 记录）")
        elif move["done_at"] is None:
            blockers.append(f"迁书 {move['records'][-1].move_id} 仅 {move['stage']}，未确认清出")
        wet_left = subtract_ranges(wet, self.valid_dry_ranges(segment))
        if wet_left:
            if move["done_at"] is not None:
                fresh = self.valid_dry_ranges(segment, after=move["done_at"])
                still = subtract_ranges(wet, fresh)
                if still:
                    blockers.append(
                        "清出后缺少覆盖湿区的新干燥观察窗（需 ≥ "
                        f"{self.policy.dry_s:g}s，且始于迁书 done 之后）"
                    )
            else:
                blockers.append("湿区尚无合格干证据覆盖")
        return blockers

    # ------------------------------------------------------------------ #
    # 快照
    # ------------------------------------------------------------------ #
    def snapshot(self) -> dict:
        cover = self.covered_segments()
        pieces = []
        for segment, seg in self.policy.segments.items():
            wet_ranges = merge_ranges(
                [r for zone in self.zones for r in zone.ranges.get(segment, [])]
            )
            dry_ranges = self.valid_dry_ranges(segment)
            for sl in seg.slices():
                piece_wet = [r for r in (r.intersection(sl.rng) for r in wet_ranges) if r]
                piece_dry = [
                    r for r in (r.intersection(sl.rng) for r in dry_ranges) if r and r.length > TOL
                ]
                pieces.append(
                    self._piece_snapshot(
                        segment, sl.area, sl.rng, piece_wet, piece_dry, cover.get(segment)
                    )
                )
        return {
            "at": self.last_at,
            "zones": [z.to_dict() for z in self.zones],
            "dry_evidence": [d.to_dict() for d in self.dry_evidence],
            "isolated": sorted(self.isolated),
            "coverage": cover,
            "pieces": pieces,
            "rejected": [r.to_dict() for r in self.rejected],
        }

    def _piece_snapshot(
        self,
        segment: str,
        area: str,
        bounds: Range,
        wet: list[Range],
        dry: list[Range],
        cover: dict | None,
    ) -> dict:
        move = self.move_state(area)
        wet_remaining = subtract_ranges(wet, dry)
        # 清出后的新干燥观察实际覆盖到的湿区部分（用于说明可复开依据）
        cleared_after_move: list[Range] = []
        if wet and move["done_at"] is not None:
            fresh = self.valid_dry_ranges(segment, after=move["done_at"])
            cleared_after_move = merge_ranges(
                [hit for w in wet for b in fresh if (hit := w.intersection(b))]
            )
        blockers = self.clearance_blockers(segment, area, wet) if wet else []

        if segment in self.isolated:
            status = "blocked"
        elif wet_remaining:
            status = "closed"
        elif cover is None:
            status = "unknown"
        elif dry:
            status = "open_verified"
        else:
            status = "open_monitored"

        return {
            "piece": f"{segment}:{area}",
            "segment": segment,
            "area": area,
            "bounds_m": bounds.as_list(),
            "covered": cover is not None,
            "coverage_source": cover,
            "wet_m": [r.as_list() for r in wet],
            "dry_verified_m": [r.as_list() for r in dry],
            "wet_remaining_m": [r.as_list() for r in wet_remaining],
            "cleared_after_move_m": [r.as_list() for r in cleared_after_move],
            "move_stage": move["stage"],
            "move_done_at": move["done_at"],
            "status": status,
            "blockers": blockers,
        }
