"""保管员工作台命令行。

示例：
  python3 -m storage.cli site onboard demo --policy policy.json --events observations.ndjson
  python3 -m storage.cli site status demo
  python3 -m storage.cli order show demo WO-Z001
  python3 -m storage.cli probe demo --url http://127.0.0.1:8765 --device end_A --action probe
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .client import DeviceClient, load_ndjson
from .store import DEFAULT_STORE, Store


def _print(value: dict | list) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _load_json(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _store(args) -> Store:
    return Store(args.state)


# ---------------------------------------------------------------------- #
def cmd_site_list(args) -> None:
    store = _store(args)
    if args.json:
        _print(store.site_names())
        return
    for name in store.site_names():
        site = store.data["sites"][name]
        print(
            f"{name}\t线段 {len(site['policy']['segments'])} 条\t"
            f"探测带 {len(site['policy']['harnesses'])} 条\t观测 {len(site['events'])} 条"
        )
    if not store.site_names():
        print("（尚未接入任何库区，用 site onboard 接入）")


def cmd_site_onboard(args) -> None:
    store = _store(args)
    policy = _load_json(args.policy)
    events = load_ndjson(args.events) if args.events else None
    store.onboard(args.name, policy, events)
    store.save()
    print(f"已接入库区 {args.name}" + (f"，摄入观测 {len(events or [])} 条" if events else ""))


def cmd_site_ingest(args) -> None:
    store = _store(args)
    if args.url:
        events = DeviceClient(args.url).fetch_all()
    else:
        events = load_ndjson(args.events)
    added = store.ingest(args.name, events)
    store.save()
    print(f"库区 {args.name} 新增观测 {added} 条（重复 seq 自动跳过）")


def cmd_site_status(args) -> None:
    result = _store(args).analyze(args.name)
    if args.json:
        _print(result)
        return
    snap = result["snapshot"]
    print(f"== 库区 {args.name}，事件时间 {snap['at']:g} ==")
    if result["rounds"]:
        print("检查轮次：" + "，".join(f"{k} 每 {v:g}s" for k, v in result["rounds"].items()))
    print(f"已确认湿区 {len(snap['zones'])} 处，施工隔离线段：{snap['isolated'] or '无'}")
    uncovered = [
        sid for sid in result["snapshot"]["pieces"] if not sid["covered"]
    ]
    if uncovered:
        print("覆盖不足（零告警不等于安全）：" + "，".join(p["piece"] for p in uncovered))
    print("\n-- 存放区片 --")
    for row in result["areas"]:
        line = (
            f"{row['piece']:<12}{row['status_label']}"
            f"\t迁书={row['move_stage']}"
        )
        if row["wet_remaining_m"]:
            line += f"\t残余湿区={row['wet_remaining_m']}"
        print(line)
        for blocker in row["blockers"]:
            print(f"    ↳ 缺凭据：{blocker}")
    print("\n-- 工单 --")
    for order in result["orders"]:
        print(f"{order['order_id']}  首报 t={order['first_confirmed_at']:g}  "
              f"残余湿区片 {len(order['residual_wet'])} 个")


def cmd_order_list(args) -> None:
    orders = _store(args).analyze(args.name)["orders"]
    if args.json:
        _print(orders)
        return
    if not orders:
        print("暂无工单（没有已确认湿区）")
    for order in orders:
        segs = ", ".join(
            f"{p['segment']}{p['wet_m']}" for p in order["physical_segments"]
        )
        print(f"{order['order_id']}  物理线段: {segs}")
        for area in order["areas"]:
            print(
                f"    {area['piece']:<10}{area['status_label']}"
                f"\t湿段 {area['wet_part_m']}"
            )
            for miss in area["missing_credentials"]:
                print(f"        缺：{miss}")


def cmd_order_show(args) -> None:
    store = _store(args)
    order = store.find_order(args.name, args.order_id)
    if order is None:
        print(f"找不到工单 {args.order_id}", file=sys.stderr)
        sys.exit(2)
    _print(order) if args.json else _render_order(order)


def _render_order(order: dict) -> None:
    print(f"工单 {order['order_id']}（湿区 {order['zone_id']}，首报 t={order['first_confirmed_at']:g}）")
    print("物理线段：")
    for seg in order["physical_segments"]:
        print(f"  {seg['segment']}: {seg['wet_m']} m（线段正向量）")
    corr = order["corroboration"]
    print(f"共同一处判定：{corr['note']}；来源 {corr['distinct_sources']}")
    if corr["cached_replays"]:
        print(f"缓存回放证据（按原接线解释）：{corr['cached_replays']}")
    print("证据链：")
    for ev in order["evidence"]:
        tag = "缓存" if ev["cached"] else "实时"
        print(
            f"  [{tag}] {ev['id']} {ev['harness']}/{ev['endpoint']} "
            f"观测 t={ev['observed_at']:g} -> {ev['ranges']}"
        )
    print("分区处置：")
    for area in order["areas"]:
        print(
            f"  {area['piece']}：{area['status_label']}，"
            f"湿段 {area['wet_part_m']}，迁书阶段 {area['move_stage']}"
        )
        for miss in area["missing_credentials"]:
            print(f"      缺凭据：{miss}")
    prog = order["progress"]
    print("实际处置进度：")
    print(f"  施工隔离线段：{prog['isolated_segments'] or '无'}（隔离范围内无法推断干燥）")
    for move in prog["moves"]:
        print(f"  迁书 {move['id']} 区={move['area']} 阶段={move['stage']} t={move['at']:g}")
    for dry in prog["dry_evidence"]:
        tag = "" if dry.get("on_zone_segment", True) else "（其他线段复测）"
        print(
            f"  干证据 {dry['id']} {dry['segment']}{dry['ranges']} "
            f"窗 {dry['window_from']:g}->{dry['window_until']:g} "
            f"{'合格' if dry['valid'] else '无效：' + dry['note']}{tag}"
        )
    if order["residual_wet"]:
        print("仍未解除的占用风险：")
        for res in order["residual_wet"]:
            print(f"  {res['piece']} {res['residual_m']}")
            for blocker in res["blockers"]:
                print(f"      缺：{blocker}")


def cmd_area_list(args) -> None:
    rows = _store(args).analyze(args.name)["areas"]
    if args.json:
        _print(rows)
        return
    for row in rows:
        print(f"{row['piece']:<12}{row['status_label']}")
        for blocker in row["blockers"]:
            print(f"    缺：{blocker}")


def cmd_round_set(args) -> None:
    store = _store(args)
    store.set_round(args.name, args.round, args.interval)
    store.save()
    print(f"库区 {args.name} 检查轮次 {args.round} 已设为每 {args.interval:g}s")


def cmd_probe(args) -> None:
    store = _store(args)
    if not args.url:
        print("--url 必填（回放服务地址）", file=sys.stderr)
        sys.exit(2)
    receipt = DeviceClient(args.url).send_intent(args.device, args.id, args.action)
    print("传输凭据（实际作用以后续设备观测为准）：")
    _print(receipt)


def cmd_replay(args) -> None:
    """不落库，直接对一份资料做一次解释，便于临时核查。"""
    from .engine import Engine
    from .orders import WorkOrderService
    from .topology import parse_policy

    policy = parse_policy(_load_json(args.policy))
    engine = Engine(policy)
    for event in load_ndjson(args.events):
        engine.ingest(event)
    result = {
        "snapshot": engine.snapshot(),
        "orders": WorkOrderService(engine).build_orders(),
    }
    _print(result)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", default=str(DEFAULT_STORE), help="本地状态文件")
    sub = parser.add_subparsers(dest="cmd", required=True)

    site = sub.add_parser("site", help="库区站点管理").add_subparsers(dest="sub", required=True)
    p = site.add_parser("list", help="列出已接入库区")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_site_list)

    p = site.add_parser("onboard", help="接入新库区")
    p.add_argument("name")
    p.add_argument("--policy", required=True)
    p.add_argument("--events")
    p.set_defaults(func=cmd_site_onboard)

    p = site.add_parser("ingest", help="追加入库观测（文件或回放服务）")
    p.add_argument("name")
    p.add_argument("--events")
    p.add_argument("--url")
    p.set_defaults(func=cmd_site_ingest)

    p = site.add_parser("status", help="湿区、覆盖与分区开放总览")
    p.add_argument("name")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_site_status)

    order = sub.add_parser("order", help="工单").add_subparsers(dest="sub", required=True)
    p = order.add_parser("list", help="工单列表")
    p.add_argument("name")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_order_list)

    p = order.add_parser("show", help="查询一条旧工单的物理线段与处置进度")
    p.add_argument("name")
    p.add_argument("order_id")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_order_show)

    p = sub.add_parser("areas", help="存放区开放/保留清单")
    p.add_argument("name")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_area_list)

    p = sub.add_parser("round", help="设置检查轮次")
    p.add_argument("name")
    p.add_argument("round")
    p.add_argument("interval", type=float)
    p.set_defaults(func=cmd_round_set)

    p = sub.add_parser("probe", help="向模拟线端下发意图")
    p.add_argument("name")
    p.add_argument("--url", required=True)
    p.add_argument("--device", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--action", required=True)
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("replay", help="对资料文件做一次离线解释")
    p.add_argument("--policy", required=True)
    p.add_argument("--events", required=True)
    p.set_defaults(func=cmd_replay)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
