# 资料协议

observations.ndjson 每行一条观测，seq 是连续的回放序号，at 是协议约定单位下的事件时间，device 是来源，kind 指明观测类型。ref 或 refs 只在类型约定给出时用来关联记录。除明示的设备独立时钟外，时间都按场地共同时间处理。

GET /observations?after=0&limit=16 返回游标之后的原始消息。GET /policy 读取现场设备与用途约定。POST /intents 收到包含 device、id、action 的结构时返回待交设备的传输凭据，实际作用另由设备观测确认。回放在进程关停时结束，不改输入资料。

距离按探测端定义的有序可达线段累计，负号表示从该段的反方向起算。政策中 cuts_m 给以线段本身正向量的区域分界。wet 距离为可能值闭区间。continuity 单独核对实际可达长度，用到的覆盖须匹配 harness 与接线物理报告。isolated 是施工隔开，无法在隔离的范围推断干。dry 仅报告探头实际能证明的线段及时间。move_books 的 received 与 done 含义不同，zone 表示被处置实体。
