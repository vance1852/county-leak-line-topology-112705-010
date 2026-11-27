"""区间与线段几何。

所有物理坐标都换算到线段本身的正向量：起点 0、终点 length_m。
探测端的距离按其有序可达线段（含反向线段 "-sX"）逐段累计；
负号表示从该线段的反方向起算。
"""
from __future__ import annotations

from dataclasses import dataclass

TOL = 1e-9


@dataclass(frozen=True)
class Range:
    """闭区间 [lo, hi]，单位米，采用线段正向量坐标。"""

    lo: float
    hi: float

    def __post_init__(self):
        if self.lo > self.hi:
            raise ValueError(f"区间无效: {self.lo} > {self.hi}")

    def overlaps(self, other: Range) -> bool:
        return self.lo <= other.hi and other.lo <= self.hi

    def touches(self, other: Range) -> bool:
        return self.lo <= other.hi and other.lo <= self.hi

    def intersection(self, other: Range) -> Range | None:
        lo, hi = max(self.lo, other.lo), min(self.hi, other.hi)
        if lo > hi:
            return None
        return Range(lo, hi)

    def union(self, other: Range) -> Range:
        return Range(min(self.lo, other.lo), max(self.hi, other.hi))

    @property
    def length(self) -> float:
        return self.hi - self.lo

    def as_list(self) -> list[float]:
        return [self.lo, self.hi]


def merge_ranges(ranges: list[Range]) -> list[Range]:
    """合并相交或端点相接的闭区间，结果按起点排序。"""
    if not ranges:
        return []
    ordered = sorted(ranges, key=lambda r: r.lo)
    merged = [ordered[0]]
    for rng in ordered[1:]:
        if rng.touches(merged[-1]):
            merged[-1] = merged[-1].union(rng)
        else:
            merged.append(rng)
    return merged


def subtract_ranges(base: list[Range], covered: list[Range]) -> list[Range]:
    """从 base 中扣掉 covered 覆盖到的部分，返回剩余闭区间列表。"""
    remaining: list[Range] = []
    for rng in base:
        pieces = [rng]
        for cov in covered:
            next_pieces: list[Range] = []
            for piece in pieces:
                cut = piece.intersection(cov)
                if cut is None:
                    next_pieces.append(piece)
                    continue
                if cut.lo > piece.lo:
                    next_pieces.append(Range(piece.lo, cut.lo))
                if cut.hi < piece.hi:
                    next_pieces.append(Range(cut.hi, piece.hi))
            pieces = next_pieces
        remaining.extend(piece for piece in pieces if piece.length > TOL)
    return merge_ranges(remaining)


def area_piece_id(segment: str, area: str) -> str:
    return f"{segment}:{area}"


@dataclass(frozen=True)
class ChainItem:
    """端路径上的一段：线段 id、是否反向、该段在累计距离中的起止。"""

    segment: str
    reversed: bool
    start_m: float
    end_m: float

    def to_local(self, distance: float) -> float:
        """累计距离 -> 线段正向量坐标。"""
        local = distance - self.start_m
        length = self.end_m - self.start_m
        return length - local if self.reversed else local


def build_chain(path: list[str], segment_lengths: dict[str, float]) -> list[ChainItem]:
    """把 policy 中的端路径（如 ["s1", "-s2"]）编译为累计距离链。"""
    chain: list[ChainItem] = []
    cursor = 0.0
    for token in path:
        reversed_ = token.startswith("-")
        seg = token[1:] if reversed_ else token
        if seg not in segment_lengths:
            raise ValueError(f"路径引用了未知线段 {token}")
        length = segment_lengths[seg]
        chain.append(ChainItem(seg, reversed_, cursor, cursor + length))
        cursor += length
    return chain


def chain_total_length(chain: list[ChainItem]) -> float:
    return chain[-1].end_m if chain else 0.0


def map_distance_interval(chain: list[ChainItem], lo: float, hi: float) -> dict[str, list[Range]]:
    """把探测端距离闭区间映射为各线段正向量坐标下的区间集合。

    距离可能横跨端路径上的多段，逐段切分。
    """
    out: dict[str, list[Range]] = {}
    window = Range(lo, hi)
    for item in chain:
        span = Range(item.start_m, item.end_m)
        hit = window.intersection(span)
        if hit is None:
            continue
        local_lo = item.to_local(hit.lo)
        local_hi = item.to_local(hit.hi)
        rng = Range(min(local_lo, local_hi), max(local_lo, local_hi))
        out.setdefault(item.segment, []).append(rng)
    return {seg: merge_ranges(ranges) for seg, ranges in out.items()}
