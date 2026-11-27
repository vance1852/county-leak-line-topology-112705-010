# 库房探测带的线段解释与分区复开

仓库提供合成的本地设备观测和回放程序。设备能力见 policy.json，原始记录和时钟约定见 [资料协议](protocol.md)。

使用 Python 3.11 标准库。项目根目录运行 `python3 bench.py` 浏览回放并检查行序。`python3 -m unittest discover -s tests -v` 用于核对资料关系和本机回放通道（隔离模式用 `PYTHONPATH=. python3 -I -m unittest discover -s tests -t . -v`）。`python3 bench.py --listen 8765` 在回环地址提供回放，`--scene` 可改用结构相同的记录。

## 保管员设备接入项目（storage 包 + keeper.py）

在回放资料之上实现线段解释、湿区确认、迁书凭据核对与分区复开判定，全部只用标准库。
读外部资料建议用隔离模式，入口脚本已显式定位包：

```bash
python3 -I keeper.py --state ./var/state.json site onboard demo \
    --policy policy.json --events observations.ndjson
```

### 命令一览

| 命令 | 作用 |
| --- | --- |
| `site onboard <名> --policy ... [--events ...]` | 接入新库区（合成房间及线段资料），可带首批观测 |
| `site ingest <名> (--events 文件 | --url http://127.0.0.1:8765)` | 追加观测，按 seq 去重；URL 方式游标分页拉全量 |
| `site status <名> [--json]` | 湿区、覆盖、各存放区片开放状态与缺失凭据总览 |
| `order list <名>` / `order show <名> WO-Z001` | 工单列表 / 查一条旧工单的物理线段与实际处置进度 |
| `areas <名>` | 哪些存放区可继续开放、哪些保留隔离 |
| `round <名> <轮次名> <间隔秒>` | 改变检查轮次约定 |
| `probe <名> --url ... --device ... --id ... --action ...` | 向模拟线端下发意图（只拿传输凭据，实际作用以设备观测为准） |
| `replay --policy ... --events ...` | 不落库，对一份资料做一次离线解释（JSON） |

### 解释规则（与 protocol.md 对应）

1. **距离到实体线段**：距离按探测端有序可达线段（含反向 `-sX`）逐段累计，负号表示从该段反方向起算，统一换算到线段正向量坐标。`cuts_m` 把线段正向量切成存放区片。
2. **可信前提**：湿点/干点只在探测带已接线、该端连续性报告与端路径物理长度吻合时才采纳；否则进 `rejected` 并注明原因。检修切开分段后失联不会被当成干燥。
3. **共同一处 vs 各自一处**：不同端头的湿点区间换算到同一线段正向量后，重叠即合并为同一湿区/工单，不重叠则各自成区；工单的 `corroboration` 给出佐证来源。
4. **接线朝向与缓存**：带 `observed_at` 的是旧缓存回放，按该时刻的历史接线解释，只并入既有湿区；换线后相同距离不替换、不新建湿区。接线历史全程保留。
5. **零告警不等于覆盖足够**：从未被可信端路径覆盖的线段片标记为 `unknown`；仅连续覆盖但无干证据的为 `open_monitored`。
6. **干证据**：`dry` 只证明探头实际给出的线段区间与时间窗，窗口长度须达到 `dry_s`；不可达线段、区间越界、窗口不足都判无效。观察窗之后出现的新湿点会撤销该范围的干结论。
7. **迁书与复开**：`move_books` 的 `received` 不能解除隔离；必须 `done` 之后再有始于 done 时刻、覆盖湿区且时长达标的新干燥观察，该片才能复开。
8. **施工隔离**：`isolated` 线段始终为 `blocked`，隔离范围内无法推断干。
9. **跨区湿段**：一个湿区跨两个存放区时，工单逐区列出可继续部分与各区还缺的定位/迁书凭据。

### 合成场景的结论

- w1（H1/end_A 15–18m）与 w2（H1/end_B 4–8m）换算后都落在 s2 正向 4–8m，判为**共同一处**；H2 的 w3 与缓存 w1-copy 再次确认同一湿区，不产生新工单。
- s2 在 6m 处切 north/middle：north 片 4–6m 有 mv-1 done 后的合格干证据（23–57，满 30s）→ 可复开；middle 片 6–8m 仅 mv-2 received 且无干证据 → 继续隔离。
- s1 施工隔离保持 `blocked`；s3 有完整干证据正常开放。

### 目录结构

```
storage/
  geometry.py   区间、端路径链与距离换算
  topology.py   policy 拓扑（线段、cuts、探测带端路径）
  engine.py     事件解释状态机（接线历史、湿区、干证据、隔离、迁书凭据）
  orders.py     工单组织、共同一处佐证、跨区凭据与处置进度
  client.py     回环 HTTP 客户端与 ndjson 读取
  store.py      多库区本地存储、检查轮次、重放分析
  cli.py        保管员工作台命令行
keeper.py       隔离模式入口
tests/          42 个单元/集成测试
```
