"""采集产物的落盘：批次 / 原始记录 / 页面快照。

**为什么原始记录先落文件，不落库**

原始记录是**证据**，不是查询面。它的用途只有一个：将来有人问"这个数哪一条来的"，
能当场翻出来。真正要查的东西是归一化之后的**竞品档案**（那是 1.6 的活，会建表）。
现在就给原始记录定一套表结构，等 1.6 的字段契约出来时大概率要推翻重来 —— 那是白做。

所以这里的形状是：
    {root}/{batch_id}/batch.json          批次元数据（采了什么、什么时候、闸门报告）
    {root}/{batch_id}/cards.jsonl         每条原始卡片一行，append-only
    {root}/{batch_id}/snapshots/*.html.gz 页面快照，压缩后存

**为什么快照要 gzip**

服务器出网只有 3 Mbps，而快照是要**从服务器出网**传到别处或备份的。
一条商品页的 HTML 动辄几百 KB，不压的话 50 条就是几十 MB。

**为什么一条记录一次 append 而不是攒完再写**

采集是长任务，中途会被风控打断（那是常态，不是异常）。攒着写的话，
一打断就什么都没留下 —— 而"打断时已经采到的东西"恰恰是最有价值的现场。
"""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

CARDS_FILE = "cards.jsonl"
BATCH_FILE = "batch.json"
SNAPSHOT_DIR = "snapshots"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_batch_id(keyword: str, *, when: datetime | None = None) -> str:
    """批次号带上关键词与时间 —— 人一眼能看出这批是什么时候采的什么。

    同行会改价改属性，所以"这批数据是什么时候的"必须能从目录名上看出来，
    不能只存在元数据里（元数据会丢，目录名不会）。
    """
    moment = when or datetime.now(timezone.utc)
    safe = "".join(ch for ch in keyword if ch not in '\\/:*?"<>|').strip() or "unnamed"
    return f"{moment.strftime('%Y%m%d-%H%M%S')}-{safe[:20]}"


class BatchStore:
    """一个批次的落盘句柄。不要跨批次复用。"""

    def __init__(self, root: Path, batch_id: str) -> None:
        self.root = Path(root)
        self.batch_id = batch_id
        self.dir = self.root / batch_id
        self.snapshots = self.dir / SNAPSHOT_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.snapshots.mkdir(parents=True, exist_ok=True)

    # ---- 批次 ------------------------------------------------------------

    def write_meta(self, meta: dict[str, Any]) -> Path:
        """写批次元数据。同一批次重复写是**覆盖**，不是追加 —— 它是状态，不是流水。"""
        payload = dict(meta)
        payload.setdefault("batch_id", self.batch_id)
        payload.setdefault("written_at", utc_now_iso())
        path = self.dir / BATCH_FILE
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def read_meta(self) -> dict[str, Any]:
        path = self.dir / BATCH_FILE
        if not path.is_file():
            raise FileNotFoundError(f"批次 {self.batch_id} 没有 {BATCH_FILE}：{path}")
        return json.loads(path.read_text(encoding="utf-8"))

    # ---- 原始记录 --------------------------------------------------------

    def append_cards(self, cards: Iterable[dict[str, Any]]) -> int:
        """把一批卡片追加进 JSONL。**一条一写、立刻 flush** —— 见模块 docstring。"""
        written = 0
        with (self.dir / CARDS_FILE).open("a", encoding="utf-8") as stream:
            for card in cards:
                stream.write(json.dumps(card, ensure_ascii=False) + "\n")
                written += 1
            stream.flush()
        return written

    def load_cards(self) -> list[dict[str, Any]]:
        path = self.dir / CARDS_FILE
        if not path.is_file():
            return []
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    # ---- 快照 ------------------------------------------------------------

    def save_snapshot(self, position: int, html: str) -> Path:
        """存一条页面快照。用排名位置命名 —— 位置本身就是后面要做统计的关键变量。"""
        path = self.snapshots / f"{position:03d}.html.gz"
        with gzip.open(path, "wt", encoding="utf-8") as stream:
            stream.write(html or "")
        return path

    def snapshot_count(self) -> int:
        return len(list(self.snapshots.glob("*.html.gz")))


def save_batch(root: Path, *, batch_id: str, meta: dict, cards: list[dict],
               snapshots: dict[int, str] | None = None) -> Path:
    """一次把批次写完。方便测试与"事后补写"。"""
    store = BatchStore(root, batch_id)
    store.write_meta(meta)
    store.append_cards(cards)
    for position, html in (snapshots or {}).items():
        store.save_snapshot(position, html)
    return store.dir
