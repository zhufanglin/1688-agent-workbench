"""采集「运行台账」的测试（1.8 后端）。

重点验四类**不做就会静默出错**的行为：

1. **同一时间只允许一个采集在跑** —— 没这条闸门时，点两下就是两份采集同时打同一个接口。
2. **进度要能被看见**（分轮报）—— 否则人以为卡住了去重启，正好触发第 1 条。
3. **进程重启后的僵尸要收尾** —— 不收尾页面会永远转圈。
4. **失败原因要落到台账** —— 只有一句"失败了"，人分不出是 AK 过期还是网络抖动。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.collector import runs as rm


# ---------------------------------------------------------------- 造数据

def _ledger(tmp_path: Path) -> rm.RunLedger:
    return rm.RunLedger(tmp_path / "runs.sqlite3")


def _wait(ledger: rm.RunLedger, run_id: str, *, timeout: float = 5.0) -> dict:
    """等这次运行不再是"活着的"。轮询而不是 sleep 固定时长 —— 免得测试忽快忽慢。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = ledger.get(run_id)
        if run and run["status"] not in rm.ALIVE_STATUSES:
            return run
        time.sleep(0.01)
    raise AssertionError(f"运行没在 {timeout}s 内结束：{ledger.get(run_id)}")


def _fake_runner(*, progress: bool = True, boom: bool = False, finish: bool = True):
    """假执行器：只写台账，不碰网络。"""

    def runner(*, run_id, ledger, storage_dir, industry, tier, rounds, ak=None, **kw):
        if progress:
            ledger.update(run_id, phase=rm.PHASE_SEARCH, done=0, total=6,
                          message="搜商品：3 个词 × 2 轮")
            for step in range(1, 4):
                ledger.update(run_id, done=step * 2, message=f"第 {step} 步")
        if boom:
            raise RuntimeError("模拟 AK 过期")
        if finish:
            ledger.update(run_id, status=rm.STATUS_DONE, phase="", done=6, total=6,
                          message="完成", rows_in_batch=17, rows_in_archive=25,
                          batch_json="x.json", batch_html="x.html")

    return runner


# ---------------------------------------------------------------- 台账

def test_create_then_get_and_list(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.create(run_id="run-a", industry="paper-box", tier=1, rounds=3)
    row = ledger.get("run-a")
    assert row is not None
    assert row["industry"] == "paper-box"
    assert row["status"] == rm.STATUS_QUEUED
    assert row["notes"] == []
    assert [r["run_id"] for r in ledger.list()] == ["run-a"]


def test_list_is_ordered_newest_first(tmp_path):
    """★ 列表**按创建时间倒序**，而且服务端显式排序。

    （教训来自上架那边：`GET /api/listing-browser/runs` 不是按时间倒序，
    于是"取最新一次运行"的代码会拿到一条随机的旧记录 —— 而报告上看起来完全正常。）
    """
    ledger = _ledger(tmp_path)
    for name in ("run-1", "run-2", "run-3"):
        ledger.create(run_id=name, industry="paper-box", tier=1, rounds=1)
        time.sleep(0.01)
    assert [r["run_id"] for r in ledger.list()] == ["run-3", "run-2", "run-1"]


def test_update_rejects_unknown_fields(tmp_path):
    """★ 拼错的字段名必须报错。

    静默忽略的后果是"进度一直是 0"，而要查很久才能发现
    —— 因为那一句看起来明明执行了。
    """
    ledger = _ledger(tmp_path)
    ledger.create(run_id="run-a", industry="paper-box", tier=1, rounds=1)
    with pytest.raises(ValueError, match="phasee"):
        ledger.update("run-a", phasee="搜商品")


def test_notes_accept_a_list_and_come_back_as_a_list(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.create(run_id="run-a", industry="paper-box", tier=1, rounds=1)
    ledger.update("run-a", notes=["有 2 件没拿到详情"])
    assert ledger.get("run-a")["notes"] == ["有 2 件没拿到详情"]


def test_percent_is_derived_and_null_without_a_total(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.create(run_id="run-a", industry="paper-box", tier=1, rounds=1)
    assert ledger.get("run-a")["percent"] is None
    ledger.update("run-a", done=3, total=12)
    assert ledger.get("run-a")["percent"] == 25


def test_active_only_returns_alive_runs(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.create(run_id="run-a", industry="paper-box", tier=1, rounds=1)
    assert ledger.active()["run_id"] == "run-a"
    ledger.update("run-a", status=rm.STATUS_DONE)
    assert ledger.active() is None


def test_restart_marks_leftover_running_runs_as_interrupted(tmp_path):
    """★★ 进程重启后，上次残留的 `running` 必须收尾。

    不收尾的后果：页面上那条运行**永远转圈**，而人只会觉得"这个功能坏了"。
    而且它还会把并发闸门永久卡住（`active()` 一直有值）。

    ★ 状态用 `interrupted` 而不是 `failed`：含义是"重新发起即可"，不是"去排查故障"。
    """
    path = tmp_path / "runs.sqlite3"
    first = rm.RunLedger(path)
    first.create(run_id="run-a", industry="paper-box", tier=1, rounds=1)
    first.update("run-a", status=rm.STATUS_RUNNING, phase=rm.PHASE_SEARCH)

    # 模拟"进程重启"：新开一个台账
    second = rm.RunLedger(path)
    row = second.get("run-a")
    assert row["status"] == rm.STATUS_INTERRUPTED
    assert "重新发起即可" in row["error"]
    assert row["finished_at"], "要写上结束时间，否则页面看不出它是被收尾的"
    assert second.active() is None, "收尾之后闸门必须能放开"


# ---------------------------------------------------------------- 管理器

def test_start_records_a_run_and_calls_the_runner(tmp_path):
    seen: dict = {}

    def runner(**kwargs):
        seen.update(kwargs)
        kwargs["ledger"].update(kwargs["run_id"], status=rm.STATUS_DONE)

    manager = rm.RunManager(tmp_path, runner=runner)
    run = manager.start(industry="paper-box", tier=1, rounds=2)
    assert run["status"] in rm.ALIVE_STATUSES
    _wait(manager.ledger, run["run_id"])
    assert seen["industry"] == "paper-box"
    assert seen["tier"] == 1 and seen["rounds"] == 2
    assert seen["storage_dir"] == tmp_path


def test_second_start_is_rejected_while_one_is_running(tmp_path):
    """★★ **并发闸门**：同一时间只允许一个采集。

    没这条闸门时，页面上点两下（或者人以为卡住了又点一次）会变成
    **两份采集同时打同一个接口** —— 配额翻倍、两个批次互相覆盖档案、
    `seen_batches` 虚增。**全都不报错。**
    """
    release = {"go": False}

    def runner(*, run_id, ledger, **kw):
        while not release["go"]:
            time.sleep(0.01)
        ledger.update(run_id, status=rm.STATUS_DONE)

    manager = rm.RunManager(tmp_path, runner=runner)
    first = manager.start(industry="paper-box")
    try:
        with pytest.raises(rm.AlreadyRunning) as caught:
            manager.start(industry="paper-box")
        assert caught.value.run["run_id"] == first["run_id"], "要告诉对方**哪一条**在跑"
    finally:
        release["go"] = True
        _wait(manager.ledger, first["run_id"])


def test_after_one_finishes_a_new_one_can_start(tmp_path):
    manager = rm.RunManager(tmp_path, runner=_fake_runner())
    first = manager.start(industry="paper-box")
    _wait(manager.ledger, first["run_id"])
    second = manager.start(industry="paper-box")
    assert second["run_id"] != first["run_id"]


def test_a_crashing_runner_lands_in_the_ledger_with_the_reason(tmp_path):
    """★★ 失败原因要落到台账。

    只写"失败了"的话，人分不出是 **AK 过期 / 配额用完 / 网络抖动** ——
    这三件事的下一步动作完全不同。
    """
    manager = rm.RunManager(tmp_path, runner=_fake_runner(boom=True))
    run = manager.start(industry="paper-box")
    row = _wait(manager.ledger, run["run_id"])
    assert row["status"] == rm.STATUS_FAILED
    assert "RuntimeError" in row["error"] and "AK 过期" in row["error"]
    assert row["finished_at"]
    assert row["notes"], "traceback 也要留一份，否则排查只能靠猜"


def test_progress_written_by_the_runner_is_visible(tmp_path):
    manager = rm.RunManager(tmp_path, runner=_fake_runner())
    run = manager.start(industry="paper-box")
    _wait(manager.ledger, run["run_id"])
    row = manager.ledger.get(run["run_id"])
    assert row["done"] == 6 and row["total"] == 6
    assert row["percent"] == 100
    assert row["rows_in_archive"] == 25


def test_manager_finishes_the_run_even_if_the_runner_forgets(tmp_path):
    """执行器忘了收尾时，管理器**兜底**把它标成完成 —— 否则闸门永远不放开。"""
    def forgetful(*, run_id, ledger, **kw):
        ledger.update(run_id, done=1, total=1)

    manager = rm.RunManager(tmp_path, runner=forgetful)
    run = manager.start(industry="paper-box")
    assert _wait(manager.ledger, run["run_id"])["status"] == rm.STATUS_DONE


def test_two_runs_in_the_same_second_do_not_collide(tmp_path):
    """run_id 用秒级时间戳，同一秒发起两次必须还能区分开。"""
    manager = rm.RunManager(tmp_path, runner=_fake_runner())
    first = manager.start(industry="paper-box")
    _wait(manager.ledger, first["run_id"])
    second = manager.start(industry="paper-box")
    _wait(manager.ledger, second["run_id"])
    assert first["run_id"] != second["run_id"]


# ---------------------------------------------------------------- 接口

class _Gate:
    """可控执行器：**卡住不返回**，直到测试显式放行。

    用它才能稳定地测"一次还在跑时再发起会怎样" ——
    换成"跑得很快的假执行器"就会变成竞态：第二条请求到达时第一条已经完成了，
    于是测的是另一件事（而它会**偶发地**通过或失败）。
    """

    def __init__(self) -> None:
        self._events: dict[str, threading.Event] = {}

    def runner(self, *, run_id, ledger, **kw):
        event = self._events.setdefault(run_id, threading.Event())
        event.wait(timeout=5.0)
        ledger.update(run_id, status=rm.STATUS_DONE, finished_at="2026-09-17T21:00:00")

    def release(self, run_id: str) -> None:
        self._events.setdefault(run_id, threading.Event()).set()


@pytest.fixture()
def client(tmp_path):
    from app.config import Settings

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path,
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    app = create_app(settings)
    # 注入假执行器：接口层的行为不需要真去采一遍。
    # W3-A 后管理器按租户分：pilot 兜底租户 = 默认租户（yangcheng）。
    from app.services import tenancy
    app.state.collector_runs_by_tenant = {
        tenancy.DEFAULT_TENANT_ID: rm.RunManager(tmp_path, runner=_fake_runner())
    }
    return TestClient(app)


@pytest.fixture()
def gated_client(tmp_path):
    """执行器会卡住的客户端 —— 用来测并发闸门。"""
    from app.config import Settings

    gate = _Gate()
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path,
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
    )
    app = create_app(settings)
    manager = rm.RunManager(tmp_path, runner=gate.runner)
    from app.services import tenancy
    app.state.collector_runs_by_tenant = {tenancy.DEFAULT_TENANT_ID: manager}
    yield TestClient(app), gate, manager
    for row in manager.ledger.list():
        gate.release(row["run_id"])


def test_start_run_answers_202_with_the_run(client):
    response = client.post("/api/collector/archive/runs",
                           json={"industry": "paper-box", "tier": 1, "rounds": 2})
    assert response.status_code == 202
    body = response.json()
    assert body["industry"] == "paper-box" and body["rounds"] == 2
    assert body["status"] in rm.ALIVE_STATUSES


def test_duplicate_start_answers_409_with_the_existing_run(gated_client):
    """★ 不是 500、也不是静默排队 —— 而是 409 并告诉对方**哪一条**在跑。

    用**卡住的**执行器来测：换成跑得快的假执行器就变成竞态
    （第二条到达时第一条已经完成），那测的就不是这件事了。
    """
    client, gate, manager = gated_client
    first = client.post("/api/collector/archive/runs", json={"industry": "paper-box"})
    assert first.status_code == 202
    second = client.post("/api/collector/archive/runs", json={"industry": "paper-box"})
    assert second.status_code == 409
    body = second.json()["error"]
    assert body["code"] == "already_running"
    assert body["details"]["run"]["run_id"] == first.json()["run_id"]
    gate.release(first.json()["run_id"])


def test_after_the_running_one_finishes_a_new_start_is_allowed(gated_client):
    """闸门是"同时只能一个"，不是"只能跑一次"。"""
    client, gate, manager = gated_client
    first = client.post("/api/collector/archive/runs", json={"industry": "paper-box"}).json()
    gate.release(first["run_id"])
    for _ in range(200):
        if manager.ledger.get(first["run_id"])["status"] not in rm.ALIVE_STATUSES:
            break
        time.sleep(0.01)
    second = client.post("/api/collector/archive/runs", json={"industry": "paper-box"})
    assert second.status_code == 202
    gate.release(second.json()["run_id"])


def test_bad_parameters_are_rejected_by_validation(client):
    """轮数/档位有范围 —— 越界由框架拦成 422，不会真的去跑。"""
    assert client.post("/api/collector/archive/runs", json={"rounds": 0}).status_code == 422
    assert client.post("/api/collector/archive/runs", json={"tier": 9}).status_code == 422
    assert client.post("/api/collector/archive/runs", json={"industry": ""}).status_code == 422


def test_reading_a_run_shows_progress_and_result(client):
    run_id = client.post("/api/collector/archive/runs",
                         json={"industry": "paper-box"}).json()["run_id"]
    # 等它跑完
    for _ in range(200):
        body = client.get(f"/api/collector/archive/runs/{run_id}").json()
        if body["status"] not in rm.ALIVE_STATUSES:
            break
        time.sleep(0.01)
    assert body["status"] == rm.STATUS_DONE
    assert body["percent"] == 100
    assert body["rows_in_archive"] == 25


def test_unknown_run_answers_404(client):
    response = client.get("/api/collector/archive/runs/run-nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "run_not_found"


def test_runs_routes_are_not_swallowed_by_the_offer_detail_route(client):
    """★ `/runs` 与 `/runs/{id}` 必须注册在 `/{offer_id}` 之前。

    否则 `/runs` 会被当成 `offer_id="runs"` 去查商品，返回
    "档案里没有这个商品：runs" —— **看起来像数据问题，不像路由问题**。
    """
    listing = client.get("/api/collector/archive/runs")
    assert listing.status_code == 200
    assert "items" in listing.json()

    detail = client.get("/api/collector/archive/runs/run-nope")
    assert detail.status_code == 404
    assert detail.json()["error"]["code"] == "run_not_found", "被 /{offer_id} 吃掉时这里会是 offer_not_in_archive"


def test_run_list_is_newest_first_over_http(client):
    ids = []
    for _ in range(2):
        ids.append(client.post("/api/collector/archive/runs",
                               json={"industry": "paper-box"}).json()["run_id"])
        # 等第一条跑完才能发起第二条（闸门）
        for _ in range(200):
            current = client.get(f"/api/collector/archive/runs/{ids[-1]}").json()
            if current["status"] not in rm.ALIVE_STATUSES:
                break
            time.sleep(0.01)
        time.sleep(0.01)
    items = client.get("/api/collector/archive/runs").json()["items"]
    assert [item["run_id"] for item in items][:2] == [ids[1], ids[0]]


# ---------------------------------------------------------------- 路由顺序（纯函数级）

def test_manager_is_reused_across_requests(tmp_path):
    """★ 运行管理器**必须挂在 app 上复用**。

    每次请求新建一个管理器 = 每次新建一个单工作线程池，
    于是"同一时间只跑一个"这条闸门**失效** —— 而失效的表现是
    "配额偶尔翻倍"，没人会想到是这里。
    """
    import inspect

    source = inspect.getsource(__import__(
        "app.api.collector", fromlist=["collector"]
    )._manager)
    assert "app.state.collector_runs" in source, "要从 app.state 上取，不能每次新建"
