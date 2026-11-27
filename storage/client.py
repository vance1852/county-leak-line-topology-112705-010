"""对接模拟线端：通过回环回放服务拉取资料与观测、下发意图。

只使用标准库 urllib。也支持直接从本地 ndjson 文件摄入（离线/测试）。
POST /intents 只拿到传输凭据，实际作用必须等设备观测确认。
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class DeviceClient:
    def __init__(self, base_url: str, timeout: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _get(self, path: str, params: dict | None = None) -> dict:
        url = self.base_url + path
        if params:
            url += "?" + urlencode(params)
        with urlopen(url, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def fetch_policy(self) -> dict:
        return self._get("/policy")

    def fetch_observations(self, after: int = 0, limit: int = 100) -> dict:
        return self._get("/observations", {"after": after, "limit": limit})

    def fetch_all(self) -> list[dict]:
        """游标分页拉全量，校验 seq 连续。"""
        events: list[dict] = []
        cursor = 0
        while True:
            page = self.fetch_observations(after=cursor, limit=100)
            batch = page["events"]
            if not batch:
                break
            events.extend(batch)
            cursor = page["cursor"]
            if len(batch) < 100:
                break
        for i, event in enumerate(events, 1):
            if event["seq"] != i:
                raise ValueError(f"回放序号不连续：期望 {i}，得到 {event['seq']}")
        return events

    def send_intent(self, device: str, intent_id: str, action: str) -> dict:
        payload = json.dumps(
            {"device": device, "id": intent_id, "action": action}, ensure_ascii=False
        ).encode("utf-8")
        req = Request(
            self.base_url + "/intents",
            data=payload,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))


def load_ndjson(path: str | Path) -> list[dict]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    for i, row in enumerate(rows, 1):
        if row["seq"] != i:
            raise ValueError(f"观测序号不连续：期望 {i}，得到 {row['seq']}")
    return rows
