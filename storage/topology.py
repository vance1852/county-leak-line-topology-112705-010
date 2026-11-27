"""场地合成资料（policy.json）的拓扑视图。

- 线段长度与 cuts_m（以线段正向量给出的区域分界）；
- 每条探测带 harness 两个端头各自的有序可达线段；
- 线段到存放区的切分：cuts 把线段正向量切成若干 area 片。
"""
from __future__ import annotations

from dataclasses import dataclass

from .geometry import ChainItem, Range, area_piece_id, build_chain, chain_total_length


@dataclass(frozen=True)
class AreaSlice:
    """线段正向量上的一个存放区片 [lo, hi]。"""

    area: str
    rng: Range


@dataclass(frozen=True)
class Segment:
    id: str
    length_m: float
    areas: tuple[str, ...]
    cuts_m: tuple[float, ...]

    def slices(self) -> list[AreaSlice]:
        bounds = [0.0, *self.cuts_m, self.length_m]
        return [
            AreaSlice(self.areas[i], Range(bounds[i], bounds[i + 1]))
            for i in range(len(self.areas))
        ]

    def area_at(self, rng: Range) -> list[tuple[str, Range]]:
        """给出区间覆盖到的存放区及落在该区内的部分。"""
        hits: list[tuple[str, Range]] = []
        for sl in self.slices():
            hit = rng.intersection(sl.rng)
            if hit is not None:
                hits.append((sl.area, hit))
        return hits


@dataclass(frozen=True)
class Harness:
    id: str
    chains: dict[str, list[ChainItem]]

    def endpoints(self) -> tuple[str, ...]:
        return tuple(self.chains)

    def expected_length(self, endpoint: str) -> float:
        return chain_total_length(self.chains[endpoint])


@dataclass(frozen=True)
class SitePolicy:
    segments: dict[str, Segment]
    harnesses: dict[str, Harness]
    dry_s: float
    raw: dict

    @property
    def segment_lengths(self) -> dict[str, float]:
        return {sid: seg.length_m for sid, seg in self.segments.items()}

    def all_area_pieces(self) -> list[tuple[str, str]]:
        pieces: list[tuple[str, str]] = []
        for seg in self.segments.values():
            for area in seg.areas:
                pieces.append((seg.id, area))
        return pieces

    def piece_label(self, segment: str, area: str) -> str:
        return area_piece_id(segment, area)


def parse_policy(policy: dict) -> SitePolicy:
    segments: dict[str, Segment] = {}
    for sid, spec in policy["segments"].items():
        areas = tuple(spec["areas"])
        cuts = tuple(float(c) for c in spec.get("cuts_m", []))
        length = float(spec["length_m"])
        if len(areas) != len(cuts) + 1:
            raise ValueError(f"线段 {sid} 的区域数与 cuts_m 不一致")
        if cuts and (min(cuts) <= 0 or max(cuts) >= length):
            raise ValueError(f"线段 {sid} 的 cuts_m 越界")
        if list(cuts) != sorted(cuts):
            raise ValueError(f"线段 {sid} 的 cuts_m 必须递增")
        segments[sid] = Segment(sid, length, areas, cuts)

    lengths = {sid: seg.length_m for sid, seg in segments.items()}
    harnesses: dict[str, Harness] = {}
    for hid, spec in policy["harnesses"].items():
        chains = {
            endpoint: build_chain(path, lengths)
            for endpoint, path in spec.items()
            if endpoint.startswith("end_")
        }
        if not chains:
            raise ValueError(f"探测带 {hid} 缺少端路径")
        harnesses[hid] = Harness(hid, chains)

    return SitePolicy(segments, harnesses, float(policy["dry_s"]), policy)
