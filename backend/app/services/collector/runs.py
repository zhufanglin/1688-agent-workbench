"""采集的运行台账：发起 / 进度 / 结果（1.8 的后端）。

## 为什么需要"台账"这一层

采集不是一次请求能做完的事：**tier1 五个词 × 3 轮 + 详情层，要几分钟**。
所以它必须是一个**有状态的长任务**：发起之后要能查"跑到哪了"，
跑完要能拿到结果在哪。

## 四条"不做就会静默出错"的设计

### ① 同一时间只允许一个采集在跑

`ThreadPoolExecutor(max_workers=1)` 把执行**串行化**，并且发起前先查有没有活着的运行。
理由很具体：页面上"发起"按钮点两下、或者人以为卡住了又点一次，
会变成**两份采集同时打同一个接口** —— 配额翻倍、两个批次互相覆盖档案、
`seen_batches` 虚增。而这些都不会报错，只会让数字慢慢变得不可信。

### ② 进度要**分轮**报，不能按词报

一个词要跑 3 轮、轮间隔 2.5 秒。按词报的话，5 个词的进度会一次跳 20% ——
"长时间不动"会让人以为卡住，然后去重启（正好触发 ① 那个问题）。
所以进度按"轮"计数（`words × rounds`），详情层再单独一个阶段。

### ③ 进程重启后，上次残留的 `running` 是**僵尸**

不清掉的话，页面会永远转圈，而人只会觉得"这个功能坏了"。
所以打开台账时把 `queued`/`running` 一律标成 **`interrupted`**，并写明原因。

### ④ 失败原因要落到台账里

`failed` 之外还要存 `error` 文本。否则页面上只有"失败了"，
而人看不出是 AK 过期、配额用完、还是网络抖动 ——
这三件事的下一步动作完全不同。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

RUNS_FILENAME = "collector-runs.sqlite3"
TABLE = "collector_run"

#: 运行状态。`interrupted` 是**我们自己加**的，不是"失败" ——
#: 它表示"服务重启过，这次没跑完"，下一步是**重新发起**，而不是排查故障。
STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_INTERRUPTED = "interrupted"
ALIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)

#: 阶段名。**给机器看的**，前端按它翻中文 —— 别把中文写进数据库当键。
PHASE_SEARCH = "search"
PHASE_DETAIL = "detail"
PHASE_ARCHIVE = "archive"
PHASE_RENDER = "render"

_DDL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  run_id TEXT PRIMARY KEY,
  industry TEXT NOT NULL,
  tier INTEGER NOT NULL,
  rounds INTEGER NOT NULL,
  status TEXT NOT NULL,
  phase TEXT NOT NULL DEFAULT '',
  done INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL DEFAULT 0,
  message TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '[]',
  batch_json TEXT NOT NULL DEFAULT '',
  batch_html TEXT NOT NULL DEFAULT '',
  rows_in_batch INTEGER NOT NULL DEFAULT 0,
  rows_in_archive INTEGER NOT NULL DEFAULT 0,
  detail_note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  finished_at TEXT NOT NULL DEFAULT ''
)
"""

_UPDATABLE = {
    "status", "phase", "done", "total", "message", "error", "notes",
    "batch_json", "batch_html", "rows_in_batch", "rows_in_archive",
    "detail_note", "finished_at",
}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


@dataclass
class RunLedger:
    """运行台账（sqlite）。**每次操作都开一次连接** —— 后台线程与请求线程会同时用它，
    长连接跨线程在 sqlite 上是要出事的。"""

    path: Path

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(_DDL)
            # ③ 僵尸清理：上次进程留下的"活着的"运行，这里一律收尾。
            db.execute(
                f"UPDATE {TABLE} SET status = ?, error = ?, finished_at = ?, updated_at = ?"
                f" WHERE status IN (?, ?)",
                (STATUS_INTERRUPTED,
                 "服务重启过，这次采集没跑完 —— 重新发起即可（不是故障）。",
                 _now(), _now(), STATUS_QUEUED, STATUS_RUNNING),
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------ 写

    def create(self, *, run_id: str, industry: str, tier: int, rounds: int) -> None:
        with self._connect() as db:
            db.execute(
                f"INSERT INTO {TABLE} (run_id, industry, tier, rounds, status, phase,"
                f" message, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, industry, tier, rounds, STATUS_QUEUED, "",
                 "已排队，等待开始", _now(), _now()),
            )

    def update(self, run_id: str, **fields: Any) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            # **不许静默忽略拼错的字段名** —— 那会让"进度一直是 0"这种问题
            # 查很久，因为写进去的那一句其实没生效。
            raise ValueError(f"台账没有这些字段：{', '.join(sorted(unknown))}")
        if not fields:
            return
        if "notes" in fields and not isinstance(fields["notes"], str):
            fields["notes"] = json.dumps(fields["notes"], ensure_ascii=False)
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._connect() as db:
            db.execute(
                f"UPDATE {TABLE} SET {assignments}, updated_at = ? WHERE run_id = ?",
                [*fields.values(), _now(), run_id],
            )

    # ------------------------------------------------------------ 读

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(f"SELECT * FROM {TABLE} WHERE run_id = ?", (run_id,)).fetchone()
        return _decode(row) if row else None

    def list(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """**按创建时间倒序**，并且**显式排序**。

        （这里的教训来自上架那边：`GET /api/listing-browser/runs` 不是按时间倒序，
        于是"取最新一次运行"这种代码会拿到一条随机的旧记录 ——
        而报告上看起来完全正常。）
        """
        with self._connect() as db:
            rows = db.execute(
                f"SELECT * FROM {TABLE} ORDER BY created_at DESC, run_id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [_decode(r) for r in rows]

    def active(self) -> dict[str, Any] | None:
        """有没有还活着的运行。① 的并发闸门靠它。"""
        with self._connect() as db:
            row = db.execute(
                f"SELECT * FROM {TABLE} WHERE status IN (?, ?)"
                f" ORDER BY created_at DESC LIMIT 1",
                ALIVE_STATUSES,
            ).fetchone()
        return _decode(row) if row else None


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    try:
        payload["notes"] = json.loads(payload.get("notes") or "[]")
    except (TypeError, ValueError):
        payload["notes"] = []
    payload["percent"] = (
        round(payload["done"] / payload["total"] * 100) if payload.get("total") else None
    )
    return payload


# ================================================================ 执行

class AlreadyRunning(RuntimeError):
    """已经有一次采集在跑。**这不是错误，是护栏** —— 调用方应当被告知存在哪一条。"""

    def __init__(self, run: Mapping[str, Any]) -> None:
        super().__init__("已经有一次采集在跑")
        self.run = dict(run)


def new_run_id(*, when: str | None = None) -> str:
    stamp = (when or time.strftime("%Y%m%d-%H%M%S"))
    return f"run-{stamp}"


class RunManager:
    """把"发起采集"包成一个有台账、有进度、不并发的东西。

    `runner` 可注入：测试里换成假的就能毫秒级验证
    「并发闸门」「失败落台账」「进度会动」这些行为，不用真采一遍。
    """

    def __init__(
        self,
        storage_dir: str | Path,
        *,
        runner: Callable[..., None] | None = None,
    ) -> None:
        self.storage_dir = Path(storage_dir)
        self.ledger = RunLedger(self.storage_dir / RUNS_FILENAME)
        self._runner = runner
        # ① 单工作线程 = 串行执行。
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="collector-run")
        self._lock = threading.Lock()

    # ------------------------------------------------------------ 发起

    def start(
        self,
        *,
        industry: str,
        tier: int = 1,
        rounds: int = 3,
        ak: str | None = None,
    ) -> dict[str, Any]:
        """发起一次采集。已有运行在跑时抛 `AlreadyRunning`。

        **先查再建**放在同一把锁里 —— 否则"两个请求同时进来"会各自查到"没有运行中"，
        然后各起一个，闸门就白设了。
        """
        with self._lock:
            active = self.ledger.active()
            if active is not None:
                raise AlreadyRunning(active)

            run_id = new_run_id()
            suffix = 0
            while self.ledger.get(run_id) is not None:  # 同一秒发起两次
                suffix += 1
                run_id = f"{new_run_id()}-{suffix}"
            self.ledger.create(run_id=run_id, industry=industry, tier=tier, rounds=rounds)

        runner = self._runner or run_collection
        self._pool.submit(self._guarded, run_id, industry, tier, rounds, ak, runner)
        created = self.ledger.get(run_id)
        assert created is not None
        return created

    def _guarded(
        self,
        run_id: str,
        industry: str,
        tier: int,
        rounds: int,
        ak: str | None,
        runner: Callable[..., None],
    ) -> None:
        """④ 任何异常都要**落到台账**，不能只留在后台线程的 traceback 里。

        否则页面上只有一句"失败了"，而人看不出是 AK 过期、配额用完、还是网络抖动
        —— 这三件事的下一步动作完全不同。
        """
        self.ledger.update(run_id, status=STATUS_RUNNING, phase=PHASE_SEARCH,
                           message="开始采集", done=0, total=0)
        try:
            runner(
                run_id=run_id,
                ledger=self.ledger,
                storage_dir=self.storage_dir,
                industry=industry,
                tier=tier,
                rounds=rounds,
                ak=ak,
            )
        except Exception as error:  # noqa: BLE001  后台线程里不能让它逃出去
            self.ledger.update(
                run_id, status=STATUS_FAILED, message="采集失败",
                error=f"{type(error).__name__}: {error}",
                notes=[traceback.format_exc(limit=3)],
                finished_at=_now(),
            )
            return
        # runner 自己负责把 status 置成 done（它知道结果），这里只兜底收尾
        current = self.ledger.get(run_id)
        if current is not None and current["status"] == STATUS_RUNNING:
            self.ledger.update(run_id, status=STATUS_DONE, finished_at=_now())

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False)


# ---------------------------------------------------------------- 真实执行

def run_collection(
    *,
    run_id: str,
    ledger: RunLedger,
    storage_dir: Path,
    industry: str,
    tier: int,
    rounds: int,
    ak: str | None = None,
    **_ignored: Any,
) -> None:
    """真跑：搜商品（多轮）→ 取详情 → 落双件套 → 写档案。

    **每一步都往台账写进度**。四步的顺序不能换：
    6. 落盘要在写档案之前 —— 档案里存的 `last_batch_id` 指向批次文件名，
       先写档案就会指向一个还不存在的文件。
    """
    from app.services.collector import api_collect as ac
    from app.services.collector import archive as ar
    from app.services.collector import industry_pack as ip
    from app.services.collector.offer_detail import DEFAULT_CHUNK, fetch_details

    if not ak:
        from app.services.collector.ai_shopkeeper import read_ak_from_env

        ak = read_ak_from_env()
    if not ak:
        raise RuntimeError("没有 AK —— 到 backend/.env 里配 ALI_1688_AK（会过期，过期就得重取）")

    pack = ip.load_pack(industry)
    words = [w.word for w in pack.words_at(tier)]
    if not words:
        raise RuntimeError(f"行业包「{industry}」在 tier ≤ {tier} 里没有词")
    prefixes = ac.prefixes_from_pack(industry)

    total_steps = len(words) * rounds
    counter = {"done": 0}

    def on_round(word: str, done: int, total: int) -> None:
        counter["done"] += 1
        ledger.update(
            run_id, phase=PHASE_SEARCH, done=counter["done"], total=total_steps,
            message=f"搜商品：{word}　第 {done}/{total} 轮",
        )

    ledger.update(run_id, phase=PHASE_SEARCH, done=0, total=total_steps,
                  message=f"搜商品：{len(words)} 个词 × {rounds} 轮")

    batch = ac.collect_batch(
        words, rounds=rounds, ak=ak, interval=ac.DEFAULT_ROUND_INTERVAL,
        prefixes=prefixes, on_round=on_round,
    )

    ids = [e.offer.offer_id for e in batch.cross_word]
    if ids:
        ledger.update(run_id, phase=PHASE_DETAIL, done=0, total=len(ids),
                      message=f"取详情：{len(ids)} 件商品")

        def on_chunk(done: int, total: int, got: int) -> None:
            ledger.update(run_id, phase=PHASE_DETAIL, done=got, total=len(ids),
                          message=f"取详情：{got}/{len(ids)} 件（第 {done}/{total} 批）")

        detail = fetch_details(ids, ak=ak, chunk=DEFAULT_CHUNK, on_chunk=on_chunk)
        ac.attach_details(batch, detail, reference_year=ac._now_year())
        detail_note = batch.detail_note

    ledger.update(run_id, phase=PHASE_RENDER, message="落盘并生成报告")
    pack_name, account = ac._pack_labels(industry)
    json_path, html_path = ac.save_batch(
        batch, storage_dir, pack_name=pack_name, account=account,
    )

    ledger.update(run_id, phase=PHASE_ARCHIVE, message="写入档案库")
    conn = ar.open_archive(storage_dir / ar.ARCHIVE_FILENAME)
    try:
        stats = ar.upsert(conn, ar.rows_from_batch(batch, industry=industry),
                          batch_id=json_path.stem)
        rows_in_archive = conn.execute(
            f"SELECT COUNT(*) AS n FROM {ar.TABLE} WHERE industry = ?", (industry,)
        ).fetchone()["n"]
    finally:
        conn.close()

    ledger.update(
        run_id, status=STATUS_DONE, phase="", done=total_steps, total=total_steps,
        message=(f"完成：跨词合并 {batch.total_kept_unique} 个商品，"
                 f"档案 {rows_in_archive} 行（新增 {stats.inserted}、"
                 f"有变化 {stats.updated}）"),
        batch_json=str(json_path), batch_html=(str(html_path) if html_path else ""),
        rows_in_batch=batch.total_kept_unique, rows_in_archive=rows_in_archive,
        detail_note=detail_note, notes=list(detail.notes),
        finished_at=_now(),
    )
