"""Controlled browser worker: offline-by-default behaviour, red lines, ledger.

No test here touches a real browser, the network, or a live shop. The fake driver
records what it was asked to do so the red lines can be asserted directly.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest

from app.services.listing_browser.contracts import (
    DEFAULT_STEPS,
    BrowserRunInput,
    FieldMapping,
)
from app.services.listing_browser.drivers import BrowserDriverError, OfflineBrowserDriver
from app.services.listing_browser.ledger import BrowserRunLedger, safe_evidence_name
from app.services.listing_browser.service import ListingBrowserService


class Settings:
    def __init__(self, tmp_path: Path, port: int = 0) -> None:
        self.storage_dir = tmp_path / "storage"
        self.listing_browser_cdp_port = port


class FakeDriver:
    """Stands in for Chrome. Records every call, invents nothing."""

    name = "cdp"

    def __init__(self, draft_id: str, *, available: bool = True,
                 page_category: str | None = None, title_readback: str | None = None,
                 page_errors: list[str] | None = None,
                 page_category_name: str | None = "玩具公仔、玩偶、娃娃玩偶",
                 main_image_filled: bool = False,
                 detail_image_count: int = 0,
                 detail_upload_result: dict | None = None,
                 publish_result: dict | None = None,
                 attribute_values: dict | None = None,
                 attribute_result: dict | None = None,
                 saved_draft_id: str = "new-draft-1") -> None:
        self.draft_id = draft_id
        self._available = available
        self.calls: list[str] = []
        self.closed = False
        # 新建草稿时，保存那一刻平台会分配一个草稿号 —— 假驱动模拟这个行为。
        self.saved_draft_id = saved_draft_id
        self.page_category = page_category or "122962005"
        self.page_category_name = page_category_name
        self._title = "旧标题"
        self._title_readback = title_readback
        self.page_errors = page_errors or []
        # 主图槽位：默认空（保持老用例的行为不变）；需要演练"替换"时置 True。
        self.main_image_filled = main_image_filled
        self.main_image_url = (
            "https://example.invalid/old-main.jpg" if main_image_filled else None
        )
        # 详情区当前有几张图（决定 keep 模式跳不跳），以及要覆盖的返回值。
        self.detail_image_count = detail_image_count
        self.detail_upload_result = detail_upload_result
        self.publish_result = publish_result
        self.attribute_values = dict(attribute_values or {})
        self.attribute_result = attribute_result
        # 发货时间：默认没有（表不存在），用例要演练"写了"就置 False。
        self.delivery_time = None
        self.delivery_time_missing = True

    def available(self) -> tuple[bool, str]:
        return (True, "假执行器可用") if self._available else (False, "假执行器不可用")

    def attach(self, draft_id: str) -> None:
        self.calls.append(f"attach:{draft_id}")
        if self._available and draft_id != self.draft_id:
            raise BrowserDriverError("草稿不一致")

    def open_new_product(self, product_type: str, category: str) -> dict:
        self.calls.append(f"open_new_product:{product_type}:{category}")
        # 新建流程落地时**还没有草稿号**：它是保存那一刻平台分配的。
        self.draft_id = ""
        self.page_category_name = category.replace(" > ", "")
        return self.facts()

    def current_draft_id(self) -> str | None:
        self.calls.append("current_draft_id")
        return self.draft_id or None

    def facts(self) -> dict:
        self.calls.append("facts")
        return {"url": "x", "draft_id": self.draft_id, "category_id": self.page_category,
                "category_name": self.page_category_name, "ready": "complete"}

    def reload(self) -> None:
        self.calls.append("reload")

    def read_title(self) -> str | None:
        self.calls.append("read_title")
        return self._title

    def write_title(self, title: str) -> str | None:
        self.calls.append(f"write_title:{title}")
        self._title = self._title_readback if self._title_readback is not None else title
        return self._title

    def filled_main_slots(self) -> int:
        return 1 if self.main_image_filled else 0

    def main_image_slot(self) -> dict:
        return {"filled": self.main_image_filled, "url": self.main_image_url,
                "text": "首张主图" if self.main_image_filled else "添加图片"}

    def upload_main_images(self, paths, replace: bool = False) -> dict:
        queue = [Path(path) for path in paths]
        if self.main_image_filled and not replace:
            return {"status": "skipped", "uploaded": 0, "filled": 1,
                    "detail": "草稿已有 1 张主图，未改动", "url": self.main_image_url}
        removed: list[str] = []
        if self.main_image_filled:
            removed = self.remove_all_main_images()
        # 只在真的上传时记账，且在删图之后：调用序列能直接读出"先删后传"。
        self.calls.append("upload:" + ",".join(path.name for path in queue))
        self.main_image_filled = True
        self.main_image_url = "https://example.invalid/a.jpg"
        return {"status": "passed", "uploaded": len(queue),
                "detail": f"假上传完成（{len(queue)} 张）", "url": self.main_image_url,
                "removed_urls": removed, "replaced_url": removed[0] if removed else None}

    def upload_main_image(self, path: Path, replace: bool = False) -> dict:
        return self.upload_main_images([path], replace=replace)

    def remove_all_main_images(self) -> list[str]:
        self.calls.append("remove_main_image")
        if not self.main_image_filled:
            return []
        removed, self.main_image_url = self.main_image_url, None
        self.main_image_filled = False
        return [removed]

    def remove_main_image(self) -> str | None:
        removed = self.remove_all_main_images()
        return removed[0] if removed else None

    def detail_image_state(self) -> dict:
        self.calls.append("detail_image_state")
        return {
            "image_count": self.detail_image_count,
            "editor_image_count": self.detail_image_count,
            "preview_screen_count": self.detail_image_count,
        }

    def upload_detail_images(self, paths, mode: str = "keep") -> dict:
        """照真实驱动的语义记账：keep 且详情区已有图 → skipped；否则按张数累加。

        keep 的判定放在这里而不是只在服务层，是为了让"不会叠第二遍"这条
        在服务级用例里也能被断言到。真实驱动侧的同一逻辑另有专门用例。
        """
        names = [Path(path).name for path in paths]
        before = self.detail_image_count
        if before and mode == "keep":
            self.calls.append(f"detail_skip:{len(names)}")
            return {
                "status": "skipped", "detail": f"详情区已有 {before} 张图，未改动",
                "uploaded": 0, "chunks": 0,
                "before": {"image_count": before}, "after": {"image_count": before},
            }
        self.calls.append("detail_upload:" + ",".join(names))
        if self.detail_upload_result is not None:
            return self.detail_upload_result
        self.detail_image_count = before + len(names)
        return {
            "status": "passed", "detail": f"已插入 {len(names)} 张详情图",
            "uploaded": len(names), "chunks": 1,
            "before": {"image_count": before},
            "after": {"image_count": self.detail_image_count},
        }

    def write_sku(self, mapping) -> dict:
        self.calls.append("write_sku")
        if not any((mapping.color_spec, mapping.height_spec,
                    mapping.price, mapping.stock is not None)):
            return {"status": "skipped", "detail": "未提供已确认的 SKU 字段值", "written": []}
        return {"status": "passed", "detail": f"颜色规格={mapping.color_spec}", "written": ["颜色规格"]}

    def write_price_ladder(self, tiers) -> dict:
        self.calls.append("write_price_ladder")
        # 记下档位，好让用例断言"数量与价格成对传下去"，而不只是"被调用了"。
        self.price_ladder = [dict(tier) for tier in tiers]
        return {
            "status": "passed",
            "detail": "；".join(f"{tier['quantity']} 件 → {tier['price']}" for tier in tiers),
            "written": [f"{tier['quantity']}→{tier['price']}" for tier in tiers],
            "problems": [],
            "readback": [[str(tier["quantity"]), str(tier["price"])] for tier in tiers],
        }

    def read_price_ladder(self):
        self.calls.append("read_price_ladder")
        return getattr(self, "price_ladder_readback", None)

    def write_delivery_time(self, value) -> dict:
        self.calls.append(f"write_delivery_time:{value}")
        if self.delivery_time_missing:
            from app.services.listing_browser.drivers import FormFieldMissing
            raise FormFieldMissing("这张表单上没有「购买数量 → 发货时间」表")
        self.delivery_time = value
        return {"status": "passed", "detail": f"发货时间={value}", "written": [value]}

    def read_delivery_time(self):
        self.calls.append("read_delivery_time")
        return getattr(self, "delivery_time", None)

    def write_dimensions(self, mapping) -> dict:
        self.calls.append("write_dimensions")
        if not mapping.dimensions():
            return {"status": "skipped", "detail": "未提供已确认的件重尺数值", "written": []}
        return {"status": "passed", "detail": "重量(g)=300", "written": ["weight_g=300"]}

    def read_fields(self) -> dict:
        self.calls.append("read_fields")
        return {
            "title": self._title, "main_image_count": 1, "main_images": ["a.jpg"],
            "color_spec": "青绿色", "height_spec": "25cm",
            "sku_inputs": ["30", "", ""], "dimension_inputs": ["20", "15", "25", "300"],
            "errors": list(self.page_errors),
        }

    def save_draft(self) -> dict:
        self.calls.append("save_draft")
        # 新建流程里，草稿号是保存这一刻才出现的 —— 假驱动照做，否则用例会
        # 悄悄依赖"保存前就已有草稿号"这个真实平台并不成立的前提。
        if not self.draft_id:
            self.draft_id = self.saved_draft_id
        return {"status": "passed", "detail": "假保存完成", "draft_id": self.draft_id}

    def read_attribute(self, prop_id: str) -> str | None:
        return self.attribute_values.get(str(prop_id))

    def write_category_attributes(self, items) -> dict:
        joined = ",".join(f"{item['name']}={item['value']}" for item in items)
        self.calls.append(f"write_category_attributes:{joined}")
        if self.attribute_result is not None:
            return self.attribute_result
        written = []
        for item in items:
            self.attribute_values[str(item["id"])] = item["value"]
            written.append(f"{item['name']}={item['value']}")
        return {"status": "passed", "detail": "；".join(written),
                "written": written, "unchanged": [], "problems": []}

    def publish_listing(self) -> dict:
        self.calls.append("publish_listing")
        if self.publish_result is not None:
            return self.publish_result
        return {
            "status": "passed", "published": True,
            "detail": "假发布完成", "detail_url": "https://example.invalid/offer/1",
        }

    def screenshot(self, target: Path) -> bool:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.calls.append("screenshot")
        return True

    def close(self) -> None:
        self.closed = True


class StubPageSession:
    """最小会话替身：够那些只测驱动编排、不碰真浏览器的用例走完。

    必须有 `auto_accept_dialogs` —— 驱动一 attach 就会装对话框接管
    （`Page.enable` 之后浏览器把 beforeunload 交给 CDP，没人回话渲染器就卡死）。
    调用都记进 `sent`，用例可以直接断言"点了哪儿、发了什么"。
    """

    def __init__(self) -> None:
        self.sent: list[str] = []

    def auto_accept_dialogs(self, accept: bool = True) -> None:
        self.sent.append("auto_accept_dialogs")

    def send(self, method, params=None, timeout=None):
        self.sent.append(method)
        return {}

    def evaluate(self, expression, timeout=None):
        return True

    def click(self, x: float, y: float) -> None:
        self.sent.append(f"click:{x},{y}")

    def type_text(self, text: str, clear: bool = True) -> None:
        self.sent.append(f"type:{text}")

    def close(self) -> None:
        self.sent.append("close")


def service_for(tmp_path: Path, driver: FakeDriver, port: int = 9222) -> ListingBrowserService:
    service = ListingBrowserService(Settings(tmp_path, port))
    driver.draft_id = driver.draft_id
    service._driver_override = driver  # noqa: SLF001 - test seam
    return service


@pytest.fixture
def patched_build(monkeypatch):
    def install(driver):
        # 签名要与真的 `build_driver` 一致（第三个参数是"用哪个发布表单打开草稿"）：
        # 少一个参数就会在执行器调用处炸成 TypeError，而报错信息完全指不到这里。
        monkeypatch.setattr(
            "app.services.listing_browser.service.build_driver",
            lambda settings, draft_id, publish_path=None: driver,
        )
        return driver

    return install


def draft_payload(**overrides) -> dict:
    payload = {
        "request_id": "run-1",
        "mapping": {
            "color_spec": "青绿色",
            "height_spec": "25cm",
            "price": "19.90",
            "stock": 30,
            "length_cm": 20,
            "width_cm": 15,
            "height_cm": 25,
            "weight_g": 300,
        },
    }
    payload.update(overrides)
    return payload


def wait_for_finish(service: ListingBrowserService, run_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    receipt = service.get_run("pilot", run_id)
    while time.time() < deadline:
        receipt = service.get_run("pilot", run_id)
        if receipt and receipt.get("status") not in (None, "RUNNING"):
            return receipt
        time.sleep(0.05)
    return receipt


# --------------------------------------------------------------------- contract


def test_price_must_be_a_two_decimal_string():
    assert FieldMapping(price="19.90").price == "19.90"
    for bad in ("19.9", "20", "abc", "1.234"):
        with pytest.raises(ValueError):
            FieldMapping(price=bad)


def test_save_draft_requires_explicit_no_publish_acknowledgement():
    BrowserRunInput(request_id="a", save_draft=False)
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="a", save_draft=True)
    assert BrowserRunInput(request_id="a", save_draft=True,
                           acknowledge_no_publish=True).save_draft is True


def test_unknown_fields_and_steps_are_rejected():
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="a", publish=True)
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="a", steps=["publish_now"])


def test_step_subset_keeps_canonical_order():
    payload = BrowserRunInput(request_id="a", steps=["save_draft", "read_page", "title"])
    assert payload.ordered_steps() == ("read_page", "title", "save_draft")


# ---------------------------------------------------------------------- offline


def test_default_driver_never_touches_a_browser(tmp_path):
    service = ListingBrowserService(Settings(tmp_path))
    status = service.status()
    assert status["driver"] == "offline"
    assert status["browser_available"] is False
    # 红线说的是"默认不发布"，而不是"永远不能发布"：发布是可以开的，
    # 但要显式打开并单独确认，而且表单有一步没通过就不发。
    assert status["red_lines"]["publish"].startswith("默认不发布")

    receipt, created = service.create_run("pilot", BrowserRunInput(**draft_payload()))
    assert created is True
    receipt = wait_for_finish(service, receipt["run_id"])
    assert receipt["status"] == "BLOCKED"
    assert receipt["browser_executed"] is False
    assert receipt["platform_saved"] is False
    assert receipt["published"] is False
    assert all(step["status"] == "blocked" for step in receipt["steps"])


def test_offline_driver_refuses_every_action():
    driver = OfflineBrowserDriver()
    for call in (lambda: driver.facts(), lambda: driver.read_title(),
                 lambda: driver.write_title("x"), lambda: driver.save_draft()):
        with pytest.raises(BrowserDriverError):
            call()


# -------------------------------------------------------------------- execution


def test_page_is_reloaded_before_any_write(tmp_path, patched_build):
    """执行器要在"服务端保存的内容"上工作：重载必须发生在任何写入之前。

    实测同一标签页反复操作后，图片弹层里的上传器会进入惰性状态（推文件毫无反应、
    永远等不到"上传成功"），只有重载页面能恢复。所以这条不是可选优化。
    """
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", save_draft=True, acknowledge_no_publish=True,
    )))
    wait_for_finish(service, receipt["run_id"])

    assert "reload" in driver.calls
    writes = [index for index, call in enumerate(driver.calls)
              if call.startswith(("write_", "upload:", "save_draft"))]
    assert writes, "这次运行应当有写入动作"
    assert driver.calls.index("reload") < min(writes)


def test_full_run_fills_reads_back_and_saves_without_publishing(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", title="青绿色双马尾人偶摆件 单款展示", save_draft=True,
        acknowledge_no_publish=True,
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    assert receipt["status"] == "PARTIAL"  # 类目属性按红线保持人工确认
    assert receipt["browser_executed"] is True
    assert receipt["platform_saved"] is True
    assert receipt["published"] is False
    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["read_page"]["status"] == "passed"
    assert steps["title"]["status"] == "passed"
    assert steps["main_image"]["status"] == "passed"
    assert steps["single_sku"]["status"] == "passed"
    assert steps["dimensions"]["status"] == "passed"
    assert steps["compare"]["status"] == "passed"
    assert steps["save_draft"]["status"] == "passed"
    assert steps["category_attributes"]["status"] == "blocked"
    assert "upload:product-original.jpg" in driver.calls
    assert "save_draft" in driver.calls
    assert "publish" not in " ".join(driver.calls)
    assert "01-页面已读取.png" in receipt["evidence"]
    assert driver.closed is True


def test_default_run_stops_before_saving(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])
    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["save_draft"]["status"] == "skipped"
    assert receipt["platform_saved"] is False
    assert "save_draft" not in driver.calls


def test_title_truncation_is_reported_as_a_failure(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1", title_readback="被平台截断的标题"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", title="这是一个会被截断的很长很长的标题",
    )))
    receipt = wait_for_finish(service, receipt["run_id"])
    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["title"]["status"] == "failed"
    assert receipt["status"] == "FAILED"


def test_missing_mapping_is_skipped_not_invented(tmp_path, patched_build, monkeypatch):
    """资料里没有、请求里也没有的字段一律 skipped，执行器不自己编一个值出来。"""
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    monkeypatch.setattr(
        "app.services.listing_browser.service.ListingBrowserService._snapshot",
        lambda self, owner, task: ({
            "draft_id": "draft-1", "category_id": "122962005", "title": None,
            "main_image_path": None, "main_image_sha256": None,
            "material_verified": False, "mapping_defaults": {},
        }, []),
    )
    receipt, _ = service.create_run("pilot", BrowserRunInput(request_id="run-empty", draft_id="draft-1"))
    receipt = wait_for_finish(service, receipt["run_id"])
    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["single_sku"]["status"] == "skipped"
    assert steps["dimensions"]["status"] == "skipped"
    assert receipt["plan"]["mapping"] == {}
    assert "未提供已确认" in steps["single_sku"]["detail"]
    assert "未提供已确认" in steps["dimensions"]["detail"]


def test_material_defaults_are_what_actually_gets_written(tmp_path, patched_build, monkeypatch):
    """资料里已确认的字段必须真的写进平台。

    这是一个回归测试：曾经「逐项比对」用合并后的字段、而「填写 SKU / 件重尺」用请求原样
    传进来的字段，于是资料里明明有件重尺，页面上却没写，比对再报不一致——自相矛盾。
    """
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    monkeypatch.setattr(
        "app.services.listing_browser.service.ListingBrowserService._snapshot",
        lambda self, owner, task: ({
            "draft_id": "draft-1", "category_id": "122962005", "title": "资料标题",
            "main_image_path": None, "main_image_sha256": None, "material_verified": False,
            "mapping_defaults": {"stock": 77, "length_cm": 20, "width_cm": 15,
                                 "height_cm": 25, "weight_g": 555},
            "mapping_notes": [],
        }, []),
    )
    # 请求里一个字段都不给，全部应当由资料带出。
    receipt, _ = service.create_run(
        "pilot", BrowserRunInput(request_id="material-only", draft_id="draft-1"))
    receipt = wait_for_finish(service, receipt["run_id"])
    steps = {step["name"]: step for step in receipt["steps"]}

    assert receipt["plan"]["mapping"] == {
        "stock": 77, "length_cm": 20, "width_cm": 15, "height_cm": 25, "weight_g": 555}
    assert steps["single_sku"]["status"] == "passed", steps["single_sku"]
    assert steps["dimensions"]["status"] == "passed", steps["dimensions"]
    assert "write_dimensions" in driver.calls
    assert "write_sku" in driver.calls


def test_confirmation_id_survives_into_the_final_receipt(tmp_path, patched_build, monkeypatch):
    """回执由后台线程写回台账，所以确认单号必须在建单时就进台账，否则会被覆盖掉。"""
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(
        request_id="with-confirmation", draft_id="draft-1", confirmation_id="conf-123"))
    receipt = wait_for_finish(service, receipt["run_id"])
    assert receipt["confirmation_id"] == "conf-123"


def test_category_is_cross_checked_and_never_reported_as_a_blind_pass(tmp_path, patched_build, monkeypatch):
    driver = patched_build(FakeDriver("draft-1", page_category="999999"))
    service = service_for(tmp_path, driver)
    monkeypatch.setattr(
        "app.services.listing_browser.service.ListingBrowserService._snapshot",
        lambda self, owner, task: ({
            "draft_id": "draft-1", "category_id": "122962005",
            "category_name": "玩具公仔、玩偶、娃娃玩偶", "title": None,
            "main_image_path": None, "main_image_sha256": None,
            "material_verified": False, "mapping_defaults": {},
        }, []),
    )
    created, _ = service.create_run("pilot", BrowserRunInput(
        request_id="cat-mismatch", draft_id="draft-1"))
    receipt = wait_for_finish(service, created["run_id"])
    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["read_page"]["status"] == "warn"
    assert "不一致" in steps["read_page"]["detail"]
    assert receipt["page_category"] == {"id": "999999", "name": "玩具公仔、玩偶、娃娃玩偶"}


def test_unreadable_category_is_a_warning_not_a_pass(tmp_path, patched_build, monkeypatch):
    """页面上既没有类目编号也没有类目路径时，必须说"没核对"，不能说"通过"。"""
    driver = patched_build(FakeDriver("draft-1", page_category=None, page_category_name=None))
    driver.page_category = None
    service = service_for(tmp_path, driver)
    monkeypatch.setattr(
        "app.services.listing_browser.service.ListingBrowserService._snapshot",
        lambda self, owner, task: ({
            "draft_id": "draft-1", "category_id": "122962005", "category_name": None,
            "title": None, "main_image_path": None, "main_image_sha256": None,
            "material_verified": False, "mapping_defaults": {},
        }, []),
    )
    receipt, _ = service.create_run("pilot", BrowserRunInput(
        request_id="cat-blind", draft_id="draft-1"))
    receipt = wait_for_finish(service, receipt["run_id"])
    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["read_page"]["status"] == "warn"
    assert "未核对类目" in steps["read_page"]["detail"]


def test_unavailable_browser_blocks_before_any_write(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1", available=False))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])
    assert receipt["status"] == "BLOCKED"
    assert receipt["browser_executed"] is False
    assert driver.calls == []


def test_wrong_open_draft_stops_the_run(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-other"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])
    assert receipt["status"] == "FAILED"
    assert receipt["platform_saved"] is False
    assert "publish" not in " ".join(driver.calls)


def test_wait_for_frame_tolerates_dialog_before_iframe():
    """弹层容器先渲染、跨域 iframe 后加载。

    只查一次会拿到 None，现象是"未找到图片弹层的跨域子帧"，看着像功能坏了，其实是竞态。
    """
    from app.services.listing_browser import cdp

    session = cdp.CdpSession.__new__(cdp.CdpSession)
    seen = {"n": 0}

    def frame_id(_url_contains):
        seen["n"] += 1
        return "FRAME-1" if seen["n"] >= 3 else None

    session.frame_id = frame_id
    assert session.wait_for_frame("picman.1688.com", timeout=5, interval=0.02) == "FRAME-1"
    assert seen["n"] >= 3

    # 一直等不到就返回 None（由调用方决定怎么报错），而不是抛异常
    session.frame_id = lambda _url: None
    assert session.wait_for_frame("never", timeout=0.2, interval=0.02) is None


def test_delivery_read_back_only_looks_at_the_selected_item():
    """读回发货时间只认**选中项**，不读整个下拉的文本。

    实测（2026-09-15 真机）：写入明明成功了，回执却报
    `点了 '48小时发货'，但读回是 '48小时发货48小时发货'` —— 因为读的是
    `.ant-select` 的 innerText，下拉展开时选项列表也在里面，值就被念了两遍。
    一条永远在响的假告警，比没有告警更糟：人会开始忽略这一行。
    """
    from app.services.listing_browser import drivers

    script = drivers.DELIVERY_CURRENT
    assert "ant-select-selection-item" in script, "Ant Design 的选中项要读"
    assert "next-select-values em" in script, "Next 那套的当前值要读"
    # 没选中时仍要能退回 placeholder（语义与改动前一致）
    assert "select.innerText" in script


def test_the_old_detail_editor_is_migrated_before_inserting():
    """详情区还是老版编辑器时，先点「迁移到新版」再插 —— 而不是直接判死。

    实测（2026-09-15 真机）：这张表单的详情区默认是**老版编辑器**，插入图片是个
    **没有文字**的图标按钮，整页滚到哪儿都搜不到"插图片"。点完「迁移到新版（推荐）」
    2 秒后才出现 `插商品 / 插文本 / 插图片 / 清空` 一整套。
    不处理的话，现象是 `详情区的「插图片」在 30 秒内没有出现` ——
    既看不出是"没渲染出来"还是"这个表单换了名字"，而这一步一失败，
    后面每一步都会被同一个异常连带 blocked。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-x")
    seen: list[str] = []
    state = {"offers_migration": True, "insert_present": True, "migrated": False}

    def fake_click(session, finder, label, timeout=20.0):
        seen.append(label)
        if "迁移到新版" in label:
            if not state["offers_migration"]:
                raise BrowserDriverError(f"{label} 在 {int(timeout)} 秒内没有出现：none")
            state["migrated"] = True
            return None
        if not state["migrated"] and not state["insert_present"]:
            raise BrowserDriverError(f"{label} 在 {int(timeout)} 秒内没有出现：none")
        return None

    driver._click_when_present = fake_click

    # 1) 已经是新版编辑器：一步到位，不许白点一次迁移
    seen.clear()
    state.update(offers_migration=True, insert_present=True, migrated=False)
    driver._open_detail_insert_dialog(object())
    assert seen == ["详情区的「插图片」"]
    assert driver.migrated_detail_editor is False

    # 2) 老版编辑器：先迁移，再插，并且记下"迁移过"
    seen.clear()
    state.update(offers_migration=True, insert_present=False, migrated=False)
    driver._open_detail_insert_dialog(object())
    assert seen == [
        "详情区的「插图片」",
        "详情区的「迁移到新版」",
        "详情区的「插图片」（迁移到新版之后）",
    ]
    assert driver.migrated_detail_editor is True

    # 3) 两个都没有：照原样报"插图片没出现"，别把结构变化说成"迁移按钮不在"
    seen.clear()
    state.update(offers_migration=False, insert_present=False, migrated=False)
    with pytest.raises(BrowserDriverError, match="插图片"):
        driver._open_detail_insert_dialog(object())


def test_operator_new_tab_is_abandoned_in_favour_of_a_clean_one(monkeypatch):
    """`operator=new` 会渲染"新建商品"的空白表单，即使 URL 里带着 draftId。

    那个页面照样有保存按钮、照样有标题输入框，URL 上的 draftId 也正确，肉眼看不出来；
    但主图槽位是空的，执行器会以为草稿没图去走上传流程——等于往一张空白表单里写。

    但**不该因此让整次运行失败**：人工浏览过之后很容易留下这种页（点一次「修改类目」
    就会带上 operator=new）。放掉它，改用自己拼的干净地址开一个。
    """
    from app.services.listing_browser import cdp
    from app.services.listing_browser.drivers import CdpBrowserDriver

    poisoned = StubPageSession()
    clean = StubPageSession()
    original = cdp.pick_healthy_page
    cdp.pick_healthy_page = lambda port, needle, probe: ({"id": "t"}, poisoned)
    try:
        driver = CdpBrowserDriver(9222, "draft-1")
        driver._guard_dialogs = lambda: None
        driver._open_draft_tab = lambda draft_id: clean

        def facts():
            if driver.session is poisoned:
                return {"url": "https://offer-new.1688.com/popular/publish.htm"
                               "?operator=new&draftId=draft-1", "draft_id": "draft-1"}
            return {"url": "https://offer-new.1688.com/popular/publish.htm"
                           "?draftId=draft-1", "draft_id": "draft-1"}

        driver.facts = facts
        driver.attach("draft-1")

        assert driver.session is clean          # 换成了自己开的干净页
        assert driver.opened_tab is True        # 回执上要说清"这页是执行器开的"
        assert poisoned.sent[-1] == "close"     # 被污染的那页被放掉了
    finally:
        cdp.pick_healthy_page = original


def test_a_clean_tab_is_reused_when_one_is_already_open(monkeypatch):
    """只带 draftId 的地址应当直接放行 —— 人工开好的页优先复用，少开一个标签页。"""
    from app.services.listing_browser import cdp
    from app.services.listing_browser.drivers import CdpBrowserDriver

    healthy = StubPageSession()
    original = cdp.pick_healthy_page
    cdp.pick_healthy_page = lambda port, needle, probe: ({"id": "t"}, healthy)
    try:
        driver = CdpBrowserDriver(9222, "draft-1")
        driver._guard_dialogs = lambda: None
        driver.facts = lambda: {"url": "https://offer-new.1688.com/popular/publish.htm"
                                       "?draftId=draft-1", "draft_id": "draft-1"}
        driver.attach("draft-1")

        assert driver.session is healthy
        assert driver.opened_tab is False
    finally:
        cdp.pick_healthy_page = original


def test_a_blank_form_from_our_own_url_is_still_refused(monkeypatch):
    """万一自己拼的地址也带了 operator=new，说明拼装逻辑坏了 —— 直接停。"""
    from app.services.listing_browser import cdp
    from app.services.listing_browser.drivers import CdpBrowserDriver

    original = cdp.pick_healthy_page
    cdp.pick_healthy_page = lambda port, needle, probe: (_ for _ in ()).throw(
        cdp.CdpError("没有可用的草稿页"))
    try:
        driver = CdpBrowserDriver(9222, "draft-1")
        driver._guard_dialogs = lambda: None
        driver._open_draft_tab = lambda draft_id: StubPageSession()
        driver.facts = lambda: {"url": "https://offer-new.1688.com/popular/publish.htm"
                                       "?operator=new&draftId=draft-1", "draft_id": "draft-1"}
        with pytest.raises(BrowserDriverError) as error:
            driver.attach("draft-1")
        assert "operator=new" in str(error.value)
        assert "空白表单" in str(error.value)
    finally:
        cdp.pick_healthy_page = original


def test_main_image_hash_mismatch_refuses_upload(tmp_path, patched_build, monkeypatch):
    driver = patched_build(FakeDriver("draft-1"))
    service = ListingBrowserService(Settings(tmp_path, 9222))
    monkeypatch.setattr(
        "app.services.listing_browser.service.build_driver",
        lambda settings, draft_id, publish_path=None: driver,
    )
    monkeypatch.setattr(
        "app.services.listing_browser.service.ListingBrowserService._snapshot",
        lambda self, owner, task: ({
            "draft_id": "draft-1", "category_id": "122962005", "title": "标题",
            "main_image_path": str(_write_fake_image(tmp_path)),
            "main_image_sha256": "0" * 64, "material_verified": False,
        }, []),
    )
    receipt, _ = service.create_run("pilot", BrowserRunInput(request_id="hash", draft_id="draft-1"))
    receipt = wait_for_finish(service, receipt["run_id"])
    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["main_image"]["status"] == "blocked"
    assert "哈希" in steps["main_image"]["detail"]
    assert not any(call.startswith("upload:") for call in driver.calls)


def _write_fake_image(tmp_path: Path) -> Path:
    path = tmp_path / "fake.jpg"
    path.write_bytes(b"not-a-real-image")
    return path


# ------------------------------------------------------------- main image mode


def test_existing_main_image_is_never_deleted_by_default(tmp_path, patched_build):
    """默认 keep：槽位已有图就记 skipped。**绝不能顺手删掉草稿里已有的主图** ——
    那可能是人工挑好的图，删了平台侧找不回来。"""
    driver = patched_build(FakeDriver("draft-1", main_image_filled=True))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])
    steps = {step["name"]: step for step in receipt["steps"]}

    assert steps["main_image"]["status"] == "skipped"
    assert "remove_main_image" not in driver.calls
    assert receipt["replaced_main_image_url"] is None
    assert "publish" not in " ".join(driver.calls)


def test_replace_mode_deletes_first_then_uploads_and_records_the_deleted_url(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1", main_image_filled=True))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", main_image_mode="replace",
    )))
    receipt = wait_for_finish(service, receipt["run_id"])
    steps = {step["name"]: step for step in receipt["steps"]}

    assert steps["main_image"]["status"] == "passed"
    assert "已替换" in steps["main_image"]["detail"]
    # 被删掉的那张图必须留在回执里，否则事后说不清删了什么
    assert receipt["replaced_main_image_url"] == "https://example.invalid/old-main.jpg"
    # 顺序：先删后传。反过来就是"旧图还在又叠一张"，等于把草稿改坏。
    assert driver.calls.index("remove_main_image") < driver.calls.index("upload:product-original.jpg")
    assert "publish" not in " ".join(driver.calls)


def test_replace_mode_on_an_empty_slot_deletes_nothing(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1", main_image_filled=False))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", main_image_mode="replace",
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    assert "remove_main_image" not in driver.calls
    assert receipt["replaced_main_image_url"] is None
    assert {s["name"]: s for s in receipt["steps"]}["main_image"]["status"] == "passed"


def test_deleting_the_main_image_counts_as_a_different_approval(tmp_path):
    """覆盖主图是破坏性选项，必须进内容指纹：审批时说"不动主图"、执行时改成"覆盖"要被拒。"""
    service = ListingBrowserService(Settings(tmp_path))
    keep = BrowserRunInput(request_id="img", draft_id="draft-1", main_image_mode="keep")
    replace = BrowserRunInput(request_id="img", draft_id="draft-1", main_image_mode="replace")

    keep_digest, keep_plan = service.fingerprint_for("pilot", keep)
    replace_digest, replace_plan = service.fingerprint_for("pilot", replace)
    assert keep_digest != replace_digest
    assert keep_plan["replaces_main_image"] is False
    assert replace_plan["replaces_main_image"] is True
    # 默认值必须是不覆盖，避免老调用方在不知情的情况下开始删图
    assert BrowserRunInput(request_id="img").main_image_mode == "keep"


# ----------------------------------------------------------------------- ledger


def test_replay_returns_the_stored_receipt(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    payload = BrowserRunInput(**draft_payload(draft_id="draft-1"))
    first, created = service.create_run("pilot", payload)
    assert created is True
    wait_for_finish(service, first["run_id"])
    again, created_again = service.create_run("pilot", payload)
    assert created_again is False
    assert again["run_id"] == first["run_id"]
    assert driver.calls.count("facts") == 1

    with pytest.raises(ValueError):
        service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1", title="换个标题")))


def test_runs_are_scoped_per_owner(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("alice", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    wait_for_finish(service, receipt["run_id"])
    assert ListingBrowserService(Settings(tmp_path), None).get_run("bob", receipt["run_id"]) is None
    assert len(service.list_runs("alice")) == 1
    assert service.list_runs("bob") == []


def test_evidence_paths_cannot_escape_the_run_directory(tmp_path):
    ledger = BrowserRunLedger(Settings(tmp_path))
    assert ledger.evidence_dir("pilot", "run-1").name == "run-1"
    assert safe_evidence_name("../../etc/passwd") == "etc_passwd"
    assert safe_evidence_name("") == "evidence"

    service = ListingBrowserService(Settings(tmp_path, 0))
    assert service.evidence_file("pilot", "run-1", "../../../secret.png") is None


# ---------------------------------------------------------------------- 发布开关


def test_publish_is_off_by_default_and_not_in_the_default_steps():
    """发布必须是显式动作，不能靠"忘了取消勾选"就发生。"""
    payload = BrowserRunInput(request_id="pub")
    assert payload.publish is False
    assert payload.acknowledge_publish is False
    assert "publish" not in payload.ordered_steps()

    # 就算请求发布，步骤表里也会把它排到最后
    asked = BrowserRunInput(request_id="pub", publish=True, acknowledge_publish=True,
                            save_draft=True)
    assert asked.ordered_steps()[-1] == "publish"


def test_publish_needs_its_own_acknowledgement():
    with pytest.raises(ValueError) as error:
        BrowserRunInput(request_id="pub", publish=True)
    assert "acknowledge_publish" in str(error.value)

    # 反过来：只存草稿时才要求"确认不会发布"
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="pub", save_draft=True)
    # 要发布时不该被迫声明"确保不发布"
    assert BrowserRunInput(request_id="pub", publish=True,
                           acknowledge_publish=True).publish is True


def test_publish_step_cannot_be_smuggled_in_through_the_step_list():
    """步骤里写 publish 但开关没开 → 直接拒，不要静默降级成"不发布"。"""
    with pytest.raises(ValueError) as error:
        BrowserRunInput(request_id="pub", steps=["read_page", "publish"])
    assert "publish=true" in str(error.value)


def test_publish_flag_is_part_of_the_approval(tmp_path):
    """审批绑内容指纹：审批的是"只存草稿"，执行时改成"发布"必须被拒。"""
    service = ListingBrowserService(Settings(tmp_path))
    base = {"request_id": "pub", "draft_id": "draft-1"}
    draft_only, _ = service.fingerprint_for("pilot", BrowserRunInput(**base))
    publishing, plan = service.fingerprint_for("pilot", BrowserRunInput(
        **base, publish=True, acknowledge_publish=True))

    assert draft_only != publishing
    assert plan["publish"] is True


def test_publish_runs_last_and_is_recorded(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", publish=True, acknowledge_publish=True, save_draft=True,
        acknowledge_no_publish=True,
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["publish"]["status"] == "passed"
    assert receipt["published"] is True
    assert receipt["publish_requested"] is True
    # 发布必须在所有写入和比对之后
    assert receipt["steps"][-1]["name"] == "publish"
    assert driver.calls.index("publish_listing") > driver.calls.index("save_draft")


def test_publish_is_refused_when_an_earlier_step_failed(tmp_path, patched_build):
    """表单内容有一项没通过就绝不发布。

    写错草稿改一下就行，发出去是客户直接看到的 —— 这是发布这一步最要紧的一条。
    """
    driver = patched_build(FakeDriver("draft-1", title_readback="平台把标题截短了"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", publish=True, acknowledge_publish=True,
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["title"]["status"] == "failed"
    assert steps["publish"]["status"] == "blocked"
    assert "已取消发布" in steps["publish"]["detail"]
    assert "publish_listing" not in driver.calls      # 一次都没点下去
    assert receipt["published"] is False
    assert receipt["status"] == "FAILED"


def test_publish_without_evidence_is_never_recorded_as_published(tmp_path, patched_build):
    """点了但页面既没报错也没成功证据 → 记 blocked，`published` 保持 False。

    宁可留一条"要人核对"的记录，也不要一个"看起来发过了"的假回执。
    """
    driver = patched_build(FakeDriver("draft-1", publish_result={
        "status": "blocked", "published": False,
        "detail": "已点击发布，但页面上既没有报错也没有成功证据，无法确认结果，请人工核对",
        "detail_url": "https://offer-new.1688.com/popular/publish.htm?draftId=draft-1",
    }))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", publish=True, acknowledge_publish=True,
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["publish"]["status"] == "blocked"
    assert receipt["published"] is False


def test_publish_errors_land_in_the_receipt(tmp_path, patched_build):
    driver = patched_build(FakeDriver("draft-1", publish_result={
        "status": "failed", "published": False,
        "detail": "点击发布后平台报错：*供货方式不能为空",
        "page_errors": ["*供货方式不能为空"],
        "detail_url": "https://offer-new.1688.com/popular/publish.htm?draftId=draft-1",
    }))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", publish=True, acknowledge_publish=True,
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    assert {step["name"]: step for step in receipt["steps"]}["publish"]["status"] == "failed"
    assert receipt["published"] is False
    assert receipt["page_errors"] == ["*供货方式不能为空"]


def test_offline_driver_refuses_to_publish():
    """默认驱动（没配调试端口）连发布方法都不该有实现。"""
    driver = OfflineBrowserDriver()
    with pytest.raises(BrowserDriverError):
        driver.publish_listing()


# ------------------------------------------------------------------ 类目属性


def _paper_box_snapshot(**extra) -> dict:
    snapshot = {
        "draft_id": "draft-1", "category_id": "127276010",
        "category_name": "包装 > 纸类包装容器 > 纸盒",
        "title": "纸盒定制", "main_image_path": None, "main_image_sha256": None,
        "detail_images": [], "material_verified": False,
    }
    snapshot.update(extra)
    return snapshot


def test_paper_box_template_matches_by_the_leaf_category_name():
    from app.services.listing_browser.category_attributes import find_template

    template = find_template("包装 > 纸类包装容器 > 纸盒")
    assert template is not None
    assert template["category_path"][-1] == "纸盒"
    assert len(template["attributes"]) == 20
    # 别的类目不该误匹配到纸盒模板
    assert find_template("玩具公仔、玩偶、娃娃玩偶") is None
    assert find_template(None) is None


def test_values_outside_the_platform_options_are_refused_before_writing():
    """填了平台不认的值等于白写一趟，要在写之前拦住。

    **但"模板里没这条属性"不能当拦住人的理由**：属性集**按表单不同** ——
    实测（2026-09-15）类目模板那 20 项来自"新建商品"那张表单，而打开草稿的那张页面上
    是另外 7 项（是否进口/加工定制/用途/纸盒类型/品牌/误差/内径）。
    写入是按**页面上的名字**当场解析编号的，所以模板不认识的项要**放行**、让页面去判；
    在这里拒绝，等于拿另一张表单的清单否掉用户在这张表单上看到的东西。
    """
    from app.services.listing_browser.category_attributes import (
        find_template, resolve_values,
    )

    template = find_template("包装 > 纸类包装容器 > 纸盒")
    items, problems = resolve_values(template, {
        "风格": "现代科技风",              # 有选项、且是合法值
        "工艺": "不存在的工艺",            # 有选项、但不是其中之一 → 拦
        "是否进口": "否",                  # 模板里没有、草稿页上有 → 放行，写入时按页面解析
        "货号": "BX-2026-001",            # 输入类，自由填写
        "层数": "九十九层",                # 选项还没抄全 → 放行，但标记"没法校验"
    })

    names = [item["name"] for item in items]
    assert "风格" in names
    assert "货号" in names
    assert "工艺" not in names
    assert "是否进口" in names, "模板里没有的项要放行 —— 页面上才是判据"
    assert any("工艺" in problem and "可选值" in problem for problem in problems)

    # 模板里的项带平台编号；模板外的项**没有**编号（写入时按名字在页面上当场解析）
    assert all(item["id"] for item in items if not item.get("not_in_template"))
    page_only = next(item for item in items if item["name"] == "是否进口")
    assert page_only["id"] is None and page_only["not_in_template"] is True

    # 三种"没法校验"要分得开：
    #   层数   —— 模板有这条、但选项没抄全
    #   风格   —— 平台本来就允许自由输入（组合框）
    #   是否进口 —— 模板里根本没这条，什么都没校验过，回执里必须说出来
    loose = next(item for item in items if item["name"] == "层数")
    assert loose["options_known"] is False and loose["free_input"] is False
    free = next(item for item in items if item["name"] == "风格")
    assert free["options_known"] is True and free["free_input"] is True
    assert page_only["options_known"] is False and page_only["free_input"] is False


def test_category_attributes_reject_blank_and_non_string_values():
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="x", category_attributes={"  ": "烫金"})
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="x", category_attributes={"工艺": "  "})
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="x", category_attributes={"工艺": 123})
    # 字符串会去掉首尾空白
    assert BrowserRunInput(
        request_id="x", category_attributes={" 工艺 ": " 烫金 "}
    ).category_attributes == {"工艺": "烫金"}


def test_category_attributes_are_written_and_recorded(tmp_path, patched_build, monkeypatch):
    driver = patched_build(FakeDriver("draft-1"))
    _use_snapshot(monkeypatch, _paper_box_snapshot())
    service = service_for(tmp_path, driver)
    payload = BrowserRunInput(**draft_payload(
        draft_id="draft-1",
        category_attributes={"工艺": "烫金", "是否可印logo": "是"},
    ))
    receipt, _ = service.create_run("pilot", payload)
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["category_attributes"]["status"] == "passed"
    # 走的是平台编号，不是属性名
    call = next(c for c in driver.calls if c.startswith("write_category_attributes:"))
    assert "工艺=烫金" in call
    assert receipt["category_attributes"]["attempted"] == 2
    assert receipt["category_attributes"]["written"] == ["工艺=烫金", "是否可印logo=是"]
    assert receipt["category_attributes"]["template"]["file"] == "paper-box.json"


def test_no_template_means_no_attribute_filling(tmp_path, patched_build, monkeypatch):
    """类目没有模板就不填、也不猜，如实报出来让人补。"""
    driver = patched_build(FakeDriver("draft-1"))
    _use_snapshot(monkeypatch, _paper_box_snapshot(category_name="玩具公仔、玩偶、娃娃玩偶"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", category_attributes={"工艺": "烫金"},
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["category_attributes"]["status"] == "blocked"
    assert any("属性模板" in reason for reason in receipt["plan"]["blocked_reasons"])
    assert not any(c.startswith("write_category_attributes") for c in driver.calls)


def test_without_attribute_values_the_step_stays_manual(tmp_path, patched_build):
    """没给值就不动属性 —— 平台并不强制填，所以记 blocked 让人来，不是 failed。"""
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["category_attributes"]["status"] == "blocked"
    assert not any(c.startswith("write_category_attributes") for c in driver.calls)


def test_partial_attribute_failure_is_a_warning_not_a_pass(tmp_path, patched_build, monkeypatch):
    """写了 1 条、失败 1 条，必须让回执说清哪条没成。"""
    driver = patched_build(FakeDriver("draft-1", attribute_result={
        "status": "warn", "detail": "工艺=烫金；未成 层数：选项里没有 '三层'",
        "written": ["工艺=烫金"], "unchanged": [],
        "problems": ["层数：选项里没有 '三层'"],
    }))
    _use_snapshot(monkeypatch, _paper_box_snapshot())
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", category_attributes={"工艺": "烫金", "层数": "三层"},
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["category_attributes"]["status"] == "warn"
    assert receipt["category_attributes"]["problems"] == ["层数：选项里没有 '三层'"]
    assert receipt["category_attributes"]["written"] == ["工艺=烫金"]


def test_attribute_values_change_the_approval(tmp_path):
    service = ListingBrowserService(Settings(tmp_path))
    base = {"request_id": "attr", "draft_id": "draft-1"}
    first, _ = service.fingerprint_for(
        "pilot", BrowserRunInput(**base, category_attributes={"工艺": "烫金"}))
    second, _ = service.fingerprint_for(
        "pilot", BrowserRunInput(**base, category_attributes={"工艺": "丝网印刷"}))
    assert first != second


def test_prop_id_must_look_like_a_platform_id():
    """属性编号会被拼进 JS 表达式，必须先卡死形态。"""
    from app.services.listing_browser.drivers import safe_prop_id

    assert safe_prop_id("894") == "894"
    assert safe_prop_id("100019052") == "100019052"
    assert safe_prop_id('1"]); alert(1);//') is None
    assert safe_prop_id("") is None
    assert safe_prop_id(None) is None


def test_real_driver_reports_an_option_that_is_not_there(monkeypatch):
    """选项里没有目标值 → 报错并把读到的选项带上，**绝不退化成"打了字就算"**。"""
    from app.services.listing_browser import drivers
    from app.services.listing_browser.drivers import CdpBrowserDriver

    monkeypatch.setattr(drivers.cdp, "element_center",
                        lambda session, finder: {"x": 10, "y": 20})
    driver = CdpBrowserDriver(9222, "draft-1")
    session = StubPageSession()
    driver.session = session
    driver._find_attr_option = lambda s, value: None
    driver._read_attr_options = lambda s: [
        {"text": "TPE", "x": 1, "y": 1}, {"text": "羊毛毡", "x": 2, "y": 2}]

    with pytest.raises(BrowserDriverError) as error:
        driver._set_attribute(session, "287", "不存在的东西")
    assert "TPE" in str(error.value)


def test_real_driver_refuses_to_click_an_option_outside_the_viewport(monkeypatch):
    """长列表里目标项在滚动容器之外时，rect 照样给得出坐标，但那对坐标点在容器外面。

    点下去什么都不会发生，还会被误判成"平台不认这个值" —— 实测踩过一次
    （「材质」30+ 项，PVC 在偏后位置）。所以滚过之后还在视口外就报错，不点空气。
    """
    from app.services.listing_browser import drivers
    from app.services.listing_browser.drivers import CdpBrowserDriver

    monkeypatch.setattr(drivers.cdp, "element_center",
                        lambda session, finder: {"x": 10, "y": 20})
    driver = CdpBrowserDriver(9222, "draft-1")
    session = StubPageSession()
    driver.session = session
    driver._find_attr_option = lambda s, value: {"x": 1, "y": 1, "in_view": False}

    with pytest.raises(BrowserDriverError) as error:
        driver._set_attribute(session, "287", "PVC")
    assert "视口" in str(error.value)


def test_real_driver_reports_when_the_click_never_takes_effect(monkeypatch):
    """点了但值没变（下拉在点击瞬间重渲染）→ 重试一次，仍不行就报错，不谎报成功。"""
    from app.services.listing_browser import drivers
    from app.services.listing_browser.drivers import CdpBrowserDriver

    monkeypatch.setattr(drivers.cdp, "element_center",
                        lambda session, finder: {"x": 10, "y": 20})
    driver = CdpBrowserDriver(9222, "draft-1")
    session = StubPageSession()
    driver.session = session
    driver._find_attr_option = lambda s, value: {"x": 1, "y": 1, "in_view": True}
    driver.read_attribute = lambda prop_id: "羊毛毡"      # 永远不变

    with pytest.raises(BrowserDriverError) as error:
        driver._set_attribute(session, "287", "PVC")
    assert "没有变化" in str(error.value)


# ------------------------------------------------------------------ 多张主图


def _main_images(tmp_path: Path, count: int = 3) -> list[Path]:
    paths = []
    for index in range(count):
        path = tmp_path / f"main-{index + 1}.jpg"
        path.write_bytes(b"not-a-real-image")
        paths.append(path)
    return paths


def test_main_image_paths_reject_duplicates_blanks_and_too_many():
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="x", main_image_paths=["a.jpg", "  "])
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="x", main_image_paths=["a.jpg", "a.jpg"])
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="x",
                        main_image_paths=[f"{i}.jpg" for i in range(6)])
    assert BrowserRunInput(request_id="x",
                           main_image_paths=["a.jpg"]).main_image_paths == ["a.jpg"]


def test_a_whole_set_of_main_images_is_uploaded_in_order(tmp_path, patched_build, monkeypatch):
    """文件夹里一套主图是 5 张，顺序就是买家看到的顺序 —— 不能乱、不能只传第一张。"""
    images = _main_images(tmp_path, 3)
    driver = patched_build(FakeDriver("draft-1"))
    _use_snapshot(monkeypatch, _paper_box_snapshot())
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1",
        main_image_paths=[str(path) for path in images],
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["main_image"]["status"] == "passed"
    call = next(item for item in driver.calls if item.startswith("upload:"))
    assert call == "upload:main-1.jpg,main-2.jpg,main-3.jpg"
    assert receipt["main_images"] == {"requested": 3, "uploaded": 3, "mode": "keep"}


def test_request_images_override_the_material_snapshot(tmp_path, patched_build, monkeypatch):
    """请求里显式给的主图优先于资料快照 —— 文件夹摄入那条链路就是走这里
    （它根本没有资料快照，图是直接从用户丢进来的文件夹里读的）。"""
    images = _main_images(tmp_path, 2)
    material = tmp_path / "from-material.jpg"
    material.write_bytes(b"material")
    driver = patched_build(FakeDriver("draft-1"))
    _use_snapshot(monkeypatch, _paper_box_snapshot(main_image_path=str(material)))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", main_image_paths=[str(path) for path in images],
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    call = next(item for item in driver.calls if item.startswith("upload:"))
    assert "from-material" not in call
    assert call == "upload:main-1.jpg,main-2.jpg"


def test_replacing_a_whole_set_of_main_images_records_every_deleted_url(
    tmp_path, patched_build, monkeypatch,
):
    images = _main_images(tmp_path, 4)
    driver = patched_build(FakeDriver("draft-1", main_image_filled=True))
    _use_snapshot(monkeypatch, _paper_box_snapshot())
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", main_image_paths=[str(path) for path in images],
        main_image_mode="replace",
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    assert receipt["replaced_main_image_url"] == "https://example.invalid/old-main.jpg"
    assert receipt["removed_main_image_urls"]
    # 顺序：先删后传。反过来就是"旧图还在又叠了一组"。
    assert driver.calls.index("remove_main_image") < driver.calls.index(
        "upload:main-1.jpg,main-2.jpg,main-3.jpg,main-4.jpg")


# ------------------------------------------------- 文件夹解析结果 → 执行器输入


def _intake_plan(tmp_path: Path, *, main_sets: int = 1, attach_detail: bool = False,
                 loose_detail: bool = True):
    """造一份文件夹解析结果：真实文件 + 真实的数据结构，方便端到端验桥接。"""
    from app.services.folder_intake.models import (
        AssetGroup, CategoryMatch, CategoryRow, ImageFacts, IntakePlan, ListingCandidate,
    )

    def group(folder: str, count: int, role: str) -> AssetGroup:
        images = []
        for index in range(count):
            path = tmp_path / folder / f"{index + 1:02d}.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"not-a-real-image")
            images.append(ImageFacts(relative_path=path.relative_to(tmp_path).as_posix(),
                                     width=800, height=800, byte_size=10,
                                     image_format="JPEG"))
        return AssetGroup(folder=folder, role=role, labels=["3C数码彩盒"], images=images)

    row = CategoryRow(row_number=12, major="彩盒类", name="3C数码类包装盒",
                      minimum_order=1000, crafts=["烫金", "覆膜"],
                      pricing="具体需根据材质、规格、工艺、数量来定价")
    candidate = ListingCandidate(
        key="c彩盒/3C#12", display_name="3C数码彩盒", major="彩盒类",
        match=CategoryMatch(row=row, confidence="exact", reason="目录名命中品类词"),
        source_folder="彩盒类图片/3C数码彩盒主图",
        main_sets=[group(f"3C/套{index + 1}", 5, "main") for index in range(main_sets)],
        detail_groups=[group("3C/详情页/images", 14, "detail")] if attach_detail else [],
        questions=["「3C数码彩盒」有 6 套备选主图，需要指定用哪一套"],
    )
    plan = IntakePlan(root=str(tmp_path), workbook_name="包装定制基本参数.xlsx",
                      categories=[row], candidates=[candidate])
    if loose_detail:
        plan.loose_groups.append(group("共用详情页/images", 14, "detail"))
    return plan


def test_the_bridge_refuses_to_pick_a_main_set_by_itself(tmp_path):
    """6 套备选主图时**必须**指定用哪一套 —— 默认第一套会把一个说不清的判断
    写进正式商品里，而主图是买家第一眼看到的东西。"""
    from app.services.listing_browser.from_intake import build_draft_request

    result = build_draft_request(_intake_plan(tmp_path, main_sets=3),
                                 "c彩盒/3C#12", request_id="req-1", draft_id="draft-1")

    assert result["ready"] is False
    assert any("必须指定用哪一套" in reason for reason in result["blocked"])
    assert result["sheet"]["main_images"] == []
    assert result["request"].get("main_image_paths") is None


def test_the_bridge_uses_the_chosen_main_set(tmp_path):
    from app.services.listing_browser.from_intake import build_draft_request

    result = build_draft_request(
        _intake_plan(tmp_path, main_sets=3), "c彩盒/3C#12",
        request_id="req-1", draft_id="draft-1", main_set_index=1)

    assert len(result["sheet"]["main_images"]) == 5
    assert all("套2" in path for path in result["sheet"]["main_images"])
    assert result["request"]["main_image_paths"] == result["sheet"]["main_images"]


def test_a_shared_detail_page_is_offered_not_silently_attached(tmp_path):
    """所有彩盒共用的那套详情页不会被自动挂上。

    目录名写着「使用时需更换产品信息处对应主图」—— 那是模板，不是成品；
    直接上架等于把一张写着别人产品信息的图挂到你的商品上。
    """
    from app.services.listing_browser.from_intake import build_draft_request

    result = build_draft_request(
        _intake_plan(tmp_path, main_sets=1, attach_detail=False),
        "c彩盒/3C#12", request_id="req-1", draft_id="draft-1", main_set_index=0)

    assert result["sheet"]["detail_images"] == []
    assert result["sheet"]["offers"]
    assert "共用详情页" in result["sheet"]["offers"][0]
    assert result["request"].get("detail_image_paths") is None


def test_the_bridge_never_invents_the_values_the_folder_does_not_have(tmp_path):
    """标题、价格、库存、件重尺文件夹里没有 —— 一律列成待办，不猜、不用模板糊一个。"""
    from app.services.listing_browser.from_intake import build_draft_request

    result = build_draft_request(
        _intake_plan(tmp_path, main_sets=1), "c彩盒/3C#12",
        request_id="req-1", draft_id="draft-1", main_set_index=0)

    asks = "；".join(result["asks"])
    assert "商品标题需要你给" in asks
    assert "单价需要你给" in asks
    assert "可售数量需要你给" in asks
    assert "件重尺" in asks
    assert result["sheet"]["will_write"]["title"] is None
    assert result["sheet"]["will_write"]["price"] is None
    # 起订量是参数表里的事实，会带进提示给人参考，但不冒充价格
    assert "起订量 1000" in asks


def test_the_bridge_output_is_a_valid_executor_request(tmp_path):
    """桥接的产出必须真的过一遍执行器契约 —— 契约改了这里会立刻发现。

    注意 `platform_category`：参数表里的品类名（「3C数码类包装盒」）和平台类目
    （「包装 > 纸类包装容器 > 纸盒」）**不是一回事**，属性模板按后者匹配。
    """
    from app.services.listing_browser.from_intake import build_draft_request

    result = build_draft_request(
        _intake_plan(tmp_path, main_sets=1), "c彩盒/3C#12",
        request_id="req-1", draft_id="draft-1", main_set_index=0,
        platform_category="包装 > 纸类包装容器 > 纸盒",
        title="3C数码盒定制 彩盒印刷 支持logo 源头工厂",
        price="2.80", stock=1000,
        dimensions={"length_cm": 20, "width_cm": 15, "height_cm": 8, "weight_g": 120},
    )

    assert result["ready"] is True
    assert result["blocked"] == []
    assert result["asks"] == []
    rebuilt = BrowserRunInput(**result["request"])
    assert rebuilt.title.startswith("3C数码盒定制")
    assert rebuilt.mapping.price == "2.80"
    assert len(rebuilt.main_image_paths or []) == 5
    # 桥接默认只写草稿，不发布
    assert rebuilt.publish is False
    # 参数表里的工艺（烫金/覆膜）能对上平台的「工艺」选项，所以自动带上了；
    # 平台这条属性只能选一个，所以只填第一个，并说明其余的由人决定。
    assert rebuilt.category_attributes == {"工艺": "烫金"}
    assert any("只能选一个" in note for note in result["sheet"]["notes"])


def test_the_bridge_says_what_it_needs_to_fill_attributes(tmp_path):
    """没给平台类目时，属性填不了 —— 直说需要什么，而不是拿业务名硬碰。"""
    from app.services.listing_browser.from_intake import build_draft_request

    result = build_draft_request(
        _intake_plan(tmp_path, main_sets=1), "c彩盒/3C#12",
        request_id="req-1", draft_id="draft-1", main_set_index=0,
        title="标题", price="2.80", stock=1,
        dimensions={"length_cm": 1, "width_cm": 1, "height_cm": 1, "weight_g": 1})

    assert result["request"].get("category_attributes") is None
    assert any("指定平台类目" in note for note in result["sheet"]["notes"])
    assert any("类目属性没有可自动填的值" in ask for ask in result["asks"])
    assert result["ready"] is False


def test_the_bridge_says_so_when_there_is_no_draft_to_write_into(tmp_path):
    """这一版执行器只写**已经存在**的草稿。新商品要先在 1688 上建一个 —— 不能假装能干。"""
    from app.services.listing_browser.from_intake import build_draft_request

    result = build_draft_request(
        _intake_plan(tmp_path, main_sets=1), "c彩盒/3C#12",
        request_id="req-1", draft_id=None, main_set_index=0,
        title="标题", price="2.80", stock=1,
        dimensions={"length_cm": 1, "width_cm": 1, "height_cm": 1, "weight_g": 1})

    assert result["ready"] is False
    assert any("没有草稿编号" in reason for reason in result["blocked"])


def test_the_bridge_rejects_an_unknown_candidate(tmp_path):
    from app.services.listing_browser.from_intake import IntakeBridgeError, build_draft_request

    with pytest.raises(IntakeBridgeError):
        build_draft_request(_intake_plan(tmp_path), "不存在的编号",
                            request_id="req-1", draft_id="draft-1")


# --------------------------------------------------------------- 新建草稿
def _create_payload(**overrides) -> dict:
    payload = {
        "request_id": "req-create",
        "create_draft": True,
        "platform_category": "包装 > 纸类包装容器 > 纸盒",
        "product_type": "加工定制",
        "title": "3C数码盒定制",
        "save_draft": True,
        "acknowledge_no_publish": True,
    }
    payload.update(overrides)
    return payload


def test_create_draft_requires_a_category_and_a_product_type():
    """新建草稿必须说清"建在哪"。

    少一个就不叫"建草稿"，叫"碰运气"：类目决定后面每个属性的名字，
    商品类型决定平台渲染哪一套表单 —— 两者都不是事后能补的。
    """
    with pytest.raises(ValueError, match="platform_category"):
        BrowserRunInput(**{**_create_payload(), "platform_category": None})
    with pytest.raises(ValueError, match="product_type"):
        BrowserRunInput(**{**_create_payload(), "product_type": None})


def test_create_draft_refuses_a_draft_id_and_an_off_switch_with_its_fields():
    """两种模式不能混着说，两边都要拦住。"""
    with pytest.raises(ValueError, match="draft_id 必须留空"):
        BrowserRunInput(**_create_payload(draft_id="draft-1"))
    # 关掉开关却还给类目 -> 调用方以为"给了类目就会新建"，实际会写错草稿
    with pytest.raises(ValueError, match="只在 create_draft=true 时有效"):
        BrowserRunInput(request_id="r", draft_id="draft-1",
                        platform_category="包装 > 纸类包装容器 > 纸盒")
    with pytest.raises(ValueError, match="create_draft=true"):
        BrowserRunInput(request_id="r", draft_id="draft-1", steps=["create_draft"])


def test_create_draft_step_always_runs_first():
    payload = BrowserRunInput(**_create_payload())
    assert payload.ordered_steps()[0] == "create_draft"
    # 它不该出现在默认步骤里：写已有草稿时我们要的恰恰是"绝不新建"。
    assert "create_draft" not in DEFAULT_STEPS


def test_create_run_walks_the_new_draft_and_reports_the_assigned_id(tmp_path, patched_build):
    """端到端：新建表单 -> 写 -> 保存 -> 拿到平台分配的草稿号。

    新建和"写已有草稿"在编排上是两条路：新建这条**不能重载页面**
    （页面是刚打开的，重载没有意义，而且重载一个还没保存的表单等于自毁），
    也不该走 attach 那条带 `operator=new` 守卫的路径。
    """
    service = ListingBrowserService(Settings(tmp_path))
    driver = patched_build(FakeDriver("", saved_draft_id="brand-new-draft"))

    receipt, created = service.create_run("pilot", BrowserRunInput(**_create_payload()))
    assert created
    done = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in done["steps"]}
    assert steps["create_draft"]["status"] == "passed"
    assert "包装 > 纸类包装容器 > 纸盒" in steps["create_draft"]["detail"]
    assert "加工定制" in steps["create_draft"]["detail"]

    assert any(call.startswith("open_new_product:加工定制:") for call in driver.calls)
    assert not any(call.startswith("attach:") for call in driver.calls), \
        "新建模式不该走 attach（那条路会把新建页当污染物挡掉）"
    assert "reload" not in driver.calls, "刚打开的表单不该被重载"

    # 关键产物：平台分配的草稿号，后续步骤（补发货信息、复查、发布）都靠它
    assert done["created_draft_id"] == "brand-new-draft"
    assert done["draft_id"] == "brand-new-draft"
    assert "brand-new-draft" in (steps["save_draft"]["detail"] or "")
    assert done["created_draft"]["product_type"] == "加工定制"


def test_create_draft_from_a_material_task_keeps_its_photos_and_title(tmp_path):
    """新建草稿 + 绑了资料任务：主图、标题要留着，只清掉草稿号。

    实测踩到的 bug：原来"新建草稿"一律不看资料快照 —— 那条规矩本意是防**本机演示资料**
    串味，但一刀切之后，新建出来的是**没有图、没有标题**的空草稿：
    预演里写着"主图 没有"，5 张照片一张都不会上传。
    """
    from app.services.listing_browser.paths import task_snapshot_provider

    bundle_root = tmp_path / "bundles"
    (bundle_root / "b1" / "assets").mkdir(parents=True)
    digests = {}
    for ordinal in (1, 2):
        target = bundle_root / "b1" / "assets" / f"p{ordinal}.jpg"
        target.write_bytes(f"image-{ordinal}".encode())
        digests[f"assets/p{ordinal}.jpg"] = hashlib.sha256(target.read_bytes()).hexdigest()
    product = {
        "title": "科技感数码包装盒定制",
        "media": [
            {"id": "m1", "role": "main", "path": "assets/p1.jpg", "original_name": "01.jpg"},
            {"id": "m2", "role": "main", "path": "assets/p2.jpg", "original_name": "02.jpg"},
        ],
        "skus": [{"price": "3.50", "stock": 20000}],
        "platform_binding": {"draft_id": "old-draft-of-another-run"},
    }

    class FakeStore:
        bundle_root = tmp_path / "bundles"

        def get_task(self, owner_id, task_id):
            return {"bundle_id": "b1", "snapshot": json.dumps(product, ensure_ascii=False)}

        def get_bundle(self, owner_id, bundle_id):
            return {"id": "b1", "files": [
                {"relative_path": path, "sha256": digest}
                for path, digest in digests.items()
            ]}

    service = ListingBrowserService(
        Settings(tmp_path), snapshot_provider=task_snapshot_provider(FakeStore()))
    # 不显式给标题：这时应当用**资料里这条商品自己的**标题，
    # 而不是本机演示资料那一件商品的标题。
    plan = service.plan("pilot", BrowserRunInput(
        **_create_payload(task_id="offline-task-1", title=None)))

    assert plan["create_draft"] is True
    assert plan["draft_id"] == "", "新建草稿的编号是保存那一刻平台给的，事先不能有"
    # 这两条就是这次踩到的坑：图与标题都属于**这件商品**，必须留着。
    assert len(plan["main_images"]) == 2
    assert plan["title"] == "科技感数码包装盒定制"
    # 类目要按**请求给的**（新建时资料侧那条类目可能还没核对过）
    assert plan["category_name"] == "包装 > 纸类包装容器 > 纸盒"


def test_create_draft_without_a_material_task_never_borrows_the_demo_fixture(tmp_path):
    """没绑资料任务时（文件夹那条链路）**绝不能用本机演示资料垫底**。

    本机那份演示资料是另一件商品的：带上它会"给新商品写上了别的商品的字段"，
    而且表面上一切正常，直到写到某个新表单上不存在的字段时才炸出来。
    """
    service = ListingBrowserService(Settings(tmp_path))
    plan = service.plan("pilot", BrowserRunInput(**_create_payload()))

    assert plan["create_draft"] is True
    assert plan["draft_id"] == ""
    assert plan["main_images"] == [], "不能把演示资料的主图带进新建的草稿"
    assert plan["mapping"] == {}, "不能把演示资料的 19.90 / 10 这类值带进来"


def test_a_new_draft_is_written_back_onto_the_material_task(tmp_path, patched_build):
    """新建出来的草稿号要自动记回资料任务 —— 否则用户在界面上再也找不到这条草稿。

    用户的原话是"最好登录了 1688 就不用管了"。草稿这一环最容易变成"必须先手工建"，
    而平台根本没有"列出我的草稿"这种能力：不回填，这条草稿就只能回 1688 后台翻。
    """
    bound: list[tuple[str, str, str]] = []

    def binder(owner_id, task_id, draft_id):
        bound.append((owner_id, task_id, draft_id))
        return {"id": task_id}

    service = ListingBrowserService(
        Settings(tmp_path), draft_binder=binder)
    driver = patched_build(FakeDriver("", saved_draft_id="fresh-draft-id"))

    receipt, _ = service.create_run(
        "pilot", BrowserRunInput(**_create_payload(task_id="offline-task-1")))
    done = wait_for_finish(service, receipt["run_id"])

    assert done["created_draft_id"] == "fresh-draft-id"
    assert done["draft_bound_to_task"] is True
    assert bound == [("pilot", "offline-task-1", "fresh-draft-id")]
    steps = {step["name"]: step for step in done["steps"]}
    assert "已把草稿编号记回资料任务" in (steps["save_draft"]["detail"] or "")


def test_a_failed_write_back_does_not_turn_a_good_run_into_a_failure(tmp_path, patched_build):
    """回填失败 ≠ 草稿没建好。草稿是真的建出来了，只能记进回执让人手工补。"""

    def binder(owner_id, task_id, draft_id):
        raise RuntimeError("数据库忙")

    service = ListingBrowserService(Settings(tmp_path), draft_binder=binder)
    driver = patched_build(FakeDriver("", saved_draft_id="fresh-draft-id"))

    receipt, _ = service.create_run(
        "pilot", BrowserRunInput(**_create_payload(task_id="offline-task-1")))
    done = wait_for_finish(service, receipt["run_id"])

    # 这次运行本来就会是 PARTIAL（资料里没有主图、也没给类目属性），
    # 关键是**没有因为记账失败被整条判死**。
    assert done["status"] != "FAILED", "草稿建好了，不该因为记账失败被判失败"
    assert "未预期的执行错误" not in (done.get("message") or "")
    assert done["draft_bound_to_task"] is False
    assert done["created_draft_id"] == "fresh-draft-id"
    steps = {step["name"]: step for step in done["steps"]}
    assert "请手工补上" in (steps["save_draft"]["detail"] or "")


def test_a_create_run_without_a_material_task_says_so_instead_of_silently_losing_the_id(
        tmp_path, patched_build):
    """没有绑定资料任务时（文件夹那条链路）草稿号无处可记，要明说。"""
    service = ListingBrowserService(Settings(tmp_path), draft_binder=lambda *a: None)
    patched_build(FakeDriver("", saved_draft_id="fresh-draft-id"))

    receipt, _ = service.create_run("pilot", BrowserRunInput(**_create_payload()))
    done = wait_for_finish(service, receipt["run_id"])

    assert done["draft_bound_to_task"] is False
    steps = {step["name"]: step for step in done["steps"]}
    assert "请手工留存" in (steps["save_draft"]["detail"] or "")


def test_create_run_without_a_draft_id_is_not_blocked_anymore(tmp_path):
    """以前"没有草稿编号"是硬卡点；现在它只是"没打开新建开关"。"""
    service = ListingBrowserService(Settings(tmp_path))
    plan = service.plan("pilot", BrowserRunInput(**_create_payload()))
    assert plan["blocked_reasons"] == []
    assert plan["draft_id"] == ""
    # 类目要按**请求给的**类目去核对页面（新建时资料侧当然没有）
    assert plan["category_name"] == "包装 > 纸类包装容器 > 纸盒"


def test_create_draft_intent_is_in_the_fingerprint(tmp_path):
    """审批单上写的是"新建一个纸盒草稿"，执行时改成"往老草稿里写"必须被拒。"""
    service = ListingBrowserService(Settings(tmp_path))
    created_run, _ = service.fingerprint_for("pilot", BrowserRunInput(**_create_payload()))
    existing_run, _ = service.fingerprint_for(
        "pilot", BrowserRunInput(request_id="req-create", draft_id="draft-1",
                                 title="3C数码盒定制", save_draft=True,
                                 acknowledge_no_publish=True))
    assert created_run != existing_run
    # 类目/商品类型换一个也要换指纹
    other, _ = service.fingerprint_for(
        "pilot", BrowserRunInput(**_create_payload(platform_category="包装 > 纸盒")))
    assert other != created_run
    other_type, _ = service.fingerprint_for(
        "pilot", BrowserRunInput(**_create_payload(product_type="现货")))
    assert other_type != created_run


def test_the_bridge_can_ask_for_a_new_draft(tmp_path):
    """桥接层：打开新建开关之后，"没有草稿编号"不再是卡点，但必须给出类目和商品类型。"""
    from app.services.listing_browser.from_intake import build_draft_request

    common = dict(
        request_id="req-1", main_set_index=0, title="3C数码盒定制 彩盒印刷",
        price="2.80", stock=1000,
        dimensions={"length_cm": 20, "width_cm": 15, "height_cm": 8, "weight_g": 120})

    ready = build_draft_request(
        _intake_plan(tmp_path, main_sets=1), "c彩盒/3C#12",
        platform_category="包装 > 纸类包装容器 > 纸盒",
        create_draft=True, product_type="加工定制", **common)

    assert ready["blocked"] == []
    assert ready["ready"] is True
    assert ready["request"]["create_draft"] is True
    assert ready["request"]["product_type"] == "加工定制"
    assert ready["sheet"]["will_write"]["create_draft"] is True

    # 少一样就还是跑不动，而且要说清缺的是哪一样
    missing_type = build_draft_request(
        _intake_plan(tmp_path, main_sets=1), "c彩盒/3C#12",
        platform_category="包装 > 纸类包装容器 > 纸盒",
        create_draft=True, **common)
    assert any("商品类型" in reason for reason in missing_type["blocked"])
    assert missing_type["ready"] is False


def test_real_driver_refuses_to_create_without_a_usable_category():
    """驱动侧的边界：商品类型不认识、类目为空，都不该走到浏览器那一步。"""
    from app.services.listing_browser.drivers import (
        CdpBrowserDriver, category_leaf, new_type_finder)

    driver = CdpBrowserDriver(9222, "create")
    with pytest.raises(BrowserDriverError, match="商品类型"):
        driver.open_new_product("定制", "包装 > 纸盒")
    with pytest.raises(BrowserDriverError, match="类目为空"):
        driver.open_new_product("加工定制", "   ")

    assert category_leaf("包装 > 纸类包装容器 > 纸盒") == "纸盒"
    assert category_leaf("纸盒") == "纸盒"
    assert category_leaf("") == ""
    # 商品类型的 finder 必须落到 label 上：点 input 本体不切换
    assert "factory_products" in new_type_finder("加工定制")
    assert "new_products" in new_type_finder("现货")


def test_real_driver_waits_for_the_confirm_button_to_become_clickable():
    """「确认类目继续完善」在选完类目之前是禁用的。

    finder 必须在禁用时返回空 —— 否则 `_click_when_present` 会去点一个灰按钮，
    然后卡在"点了但页面没反应"，而那看起来像选择器写错了。
    """
    from app.services.listing_browser.drivers import NEW_CONFIRM_BUTTON, NEW_FORM_READY

    assert "btn.disabled" in NEW_CONFIRM_BUTTON
    # 落地判据要比"标题框出现"更严：还要有保存按钮，否则表单只渲染了一半就开始写
    assert "saveDraftButton" in NEW_FORM_READY


# ------------------------------------------------------------ 主图分批（真机踩出来的）
def test_main_images_are_pushed_in_batches_the_picker_accepts():
    """主图必须分批推：同一次弹层最多只收 4 张（5 个槽全空时上限也写着 4）。

    这条不是优化。实测把 5 张一次推进去，第 5 张会「上传失败」，
    计数停在 4/4 —— 弹层看着一切正常，错误信号只有队列里一行小字。
    所以驱动要按弹层自己报的上限分批：插 4 张 → 弹层自动关 → 再开一次收剩下的。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = StubPageSession()
    batches: list[int] = []

    def round_(session, paths):
        take = min(4, len(paths))     # 模拟平台：一次最多 4 张
        batches.append(take)
        return take

    driver._push_main_round = round_
    result = driver._push_main_images(
        driver.session, [Path(f"{index}.jpg") for index in range(5)])

    assert batches == [4, 1], f"应当分两批推，实际 {batches}"
    assert result["inserted"] == 5
    assert result["skipped"] == []
    assert result["rounds"] == 2


def test_main_images_stop_when_the_picker_takes_nothing_more():
    """上限随空槽变少而变少；某一轮收 0 张就停，剩下的如实报出来。

    真机上的实际节奏是：空 5 槽时上限 4 → 插完变 1 → 插完变 0（没有再开的必要）。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = StubPageSession()
    limits = [4, 1, 0]
    calls = {"n": 0}

    def round_(session, paths):
        take = min(limits[calls["n"]], len(paths))
        calls["n"] += 1
        return take

    driver._push_main_round = round_
    result = driver._push_main_images(
        driver.session, [Path(f"{index}.jpg") for index in range(5)])

    assert result["inserted"] == 5
    assert result["skipped"] == []

    # 平台中途一张都不肯再收：停，并说清楚还剩哪几张
    driver2 = CdpBrowserDriver(9222, "draft-1")
    driver2.session = StubPageSession()
    limits2 = [2, 0]
    calls2 = {"n": 0}

    def round2(session, paths):
        take = min(limits2[calls2["n"]], len(paths))
        calls2["n"] += 1
        return take

    driver2._push_main_round = round2
    result2 = driver2._push_main_images(
        driver2.session, [Path(f"{index}.jpg") for index in range(5)])

    assert result2["inserted"] == 2
    assert [Path(item).name for item in result2["skipped"]] == ["2.jpg", "3.jpg", "4.jpg"]


def test_main_images_keep_what_already_went_in_when_a_later_batch_fails():
    """第一批真的插进去了、第二批失败 —— 不能说成"整体失败"。

    说成整体失败的话，人会以为一张都没进去、草稿没变，而它其实已经变了。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = StubPageSession()
    driver._dismiss_dialog = lambda session: None
    calls = {"n": 0}

    def round_(session, paths):
        calls["n"] += 1
        if calls["n"] == 1:
            return 4
        raise BrowserDriverError("第二批上传失败")

    driver._push_main_round = round_
    result = driver._push_main_images(
        driver.session, [Path(f"{index}.jpg") for index in range(5)])

    assert result["inserted"] == 4
    assert len(result["skipped"]) == 1
    assert "第二批上传失败" in str(result["failure"])


def test_main_images_never_exceed_the_platform_slot_limit():
    """平台侧总量是 5 个主图位，多给就整批拒绝（不猜、不偷偷丢掉多的）。"""
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = StubPageSession()
    result = driver.upload_main_images([Path(f"{index}.jpg") for index in range(6)])
    assert result["status"] == "failed"
    assert "最多 5 张" in result["detail"]


def test_picker_capacity_falls_back_when_the_counter_never_shows_up():
    """读不到弹层自己的上限时，退回"推全部"，由计数判据兜底 —— 不要卡死在等待里。"""
    from app.services.listing_browser.drivers import CdpBrowserDriver

    class NoCounter(StubPageSession):
        def evaluate(self, expression, context_id=None, timeout=None):
            return {}

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = NoCounter()
    assert driver._picker_capacity(NoCounter(), 1, fallback=5) == 5



def test_the_bridge_rejects_an_unknown_candidate(tmp_path):
    from app.services.listing_browser.from_intake import IntakeBridgeError, build_draft_request

    with pytest.raises(IntakeBridgeError):
        build_draft_request(_intake_plan(tmp_path), "不存在的编号",
                            request_id="req-1", draft_id="draft-1")


# ------------------------------------------------------- 发布前人工清单


def test_manual_checklist_is_always_present_and_never_claims_ready(tmp_path):
    service = ListingBrowserService(Settings(tmp_path))
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload()))
    receipt = wait_for_finish(service, receipt["run_id"])

    assert receipt["publish_ready"] is False
    assert "默认只写草稿" in receipt["publish_note"]
    labels = [item["label"] for item in receipt["manual_checklist"]]
    assert labels == ["发货地址", "买家保障发货时间", "类目属性", "首张主图比例"]
    assert all(item["required_before_publish"] for item in receipt["manual_checklist"])
    # 离线运行没有页面信号，全部记为"本次未报错"，不谎称已处理。
    assert {item["state"] for item in receipt["manual_checklist"]} == {"not_reported_now"}


def test_manual_checklist_records_what_the_page_actually_reported(tmp_path, patched_build):
    driver = patched_build(FakeDriver(
        "draft-1", page_errors=["第1行的发货时间为必填项", "您的第2张主图不满足1:1比例要求"],
    ))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])

    items = {item["key"]: item for item in receipt["manual_checklist"]}
    assert items["buyer_protection_delivery_time"]["state"] == "page_reported"
    assert "发货时间" in items["buyer_protection_delivery_time"]["detail"]
    # 主图步骤本次是 skipped（首图已存在），所以以页面信号为准，标成 page_reported。
    assert items["primary_image_ratio"]["state"] == "page_reported"
    assert "比例" in items["primary_image_ratio"]["detail"]
    assert items["category_attributes"]["state"] == "executor_blocked"
    assert items["send_address"]["state"] == "not_reported_now"
    # 平台错误原样保留，不允许被清单吞掉
    assert "第1行的发货时间为必填项" in receipt["page_errors"]


def test_manual_checklist_survives_a_blocked_run(tmp_path):
    service = ListingBrowserService(Settings(tmp_path))  # offline 驱动
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload()))
    receipt = wait_for_finish(service, receipt["run_id"])
    assert receipt["status"] == "BLOCKED"
    assert len(receipt["manual_checklist"]) == 4


# ------------------------------------------------------------------------- http


def build_app(tmp_path: Path, port: int = 0):
    from app.config import Settings as AppSettings
    from app.main import create_app

    settings = AppSettings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=False,
        listing_browser_cdp_port=port,
    )

    def forbidden_model_factory(_session):
        raise AssertionError("browser worker must not touch a model")

    return create_app(settings, model_gateway_factory=forbidden_model_factory)


def test_offline_task_id_drives_the_whole_approval_chain(tmp_path):
    """离线任务编号不是 tasks 表里的行，但必须能驱动申请→审批→执行整条链。

    回归的是"两个 task_id 命名空间撞名"：审批门要求 agent 任务编号，
    而调用方给的是离线任务编号，之前会直接 404。
    """
    from fastapi.testclient import TestClient

    with TestClient(build_app(tmp_path)) as client:
        imported = client.post("/api/listing-offline/tasks/from-verified-package")
        assert imported.status_code == 201, imported.text
        task = imported.json()
        assert task["validation"]["status"] == "VALID", task["validation"]["issues"]
        assert task["platform_binding"]["present"] is True
        assert task["platform_binding"]["carries_publish_authority"] is False
        offline_task_id = task["task_id"]

        # 执行器的计划应当完全来自任务资料，不需要调用方给草稿号或字段
        plan = client.post("/api/listing-browser/plan", json={
            "request_id": "offline-plan", "task_id": offline_task_id}).json()
        assert plan["draft_id"] == task["platform_binding"]["draft_id"]
        assert plan["category_name"] == task["platform_binding"]["category_name"]
        assert plan["mapping"]["price"] == "19.90"
        assert plan["blocked_reasons"] == []

        requested = client.post("/api/listing-browser/requests", json={
            "request_id": "offline-run", "task_id": offline_task_id})
        assert requested.status_code == 201, requested.text
        card = requested.json()
        # 确认单挂在 wrapper agent 任务上，但摘要里带得出离线任务，审批人不会看到一张白单
        assert card["task_id"] != offline_task_id

        approved = approve(client, card["confirmation_id"], card["confirmation_version"])
        assert approved.status_code == 200, approved.text

        created = client.post("/api/listing-browser/runs", json={
            "request_id": "offline-run", "task_id": offline_task_id,
            "confirmation_id": card["confirmation_id"]})
        assert created.status_code == 202, created.text
        for _ in range(100):
            receipt = client.get(
                f"/api/listing-browser/runs/{created.json()['run_id']}").json()
            if receipt["status"] != "RUNNING":
                break
            time.sleep(0.05)
        assert receipt["status"] == "BLOCKED"          # offline 驱动：不碰草稿
        assert receipt["confirmation_id"] == card["confirmation_id"]
        assert receipt["published"] is False

        # 任务投影必须反映这次执行，而不是永远写死 browser_executed=False
        refreshed = client.get(f"/api/listing-offline/tasks/{offline_task_id}").json()
        assert refreshed["browser"]["run_count"] == 1
        assert refreshed["browser"]["latest"]["status"] == "BLOCKED"
        assert refreshed["browser_executed"] is False   # offline 驱动没有真跑
        assert refreshed["platform_saved"] is False


def test_unknown_task_id_is_rejected(tmp_path):
    from fastapi.testclient import TestClient

    with TestClient(build_app(tmp_path)) as client:
        response = client.post("/api/listing-browser/requests", json={
            "request_id": "ghost", "task_id": "no-such-task"})
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "task_not_found"


def approve(client, confirmation_id: str, version: int = 1, key: str = "approve-1"):
    return client.post(
        f"/api/confirmations/{confirmation_id}/approve",
        json={"version": version, "idempotency_key": key},
    )


def apply_and_approve(client, payload: dict, key: str = "approve-1") -> dict:
    """申请执行 → 通过确认单，返回可直接用于执行的请求体。

    执行体的内容必须与申请时一致（除 request_id），否则指纹不匹配会被拒；
    `task_id` 会影响资料来源，所以**不能**在执行体里另加，确认单已经绑了任务。
    """
    requested = client.post("/api/listing-browser/requests", json=payload)
    assert requested.status_code == 201, requested.text
    card = requested.json()
    approved = approve(client, card["confirmation_id"], card["confirmation_version"], key)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    return {**payload, "confirmation_id": card["confirmation_id"]}, card


def test_draft_url_follows_the_form_the_template_came_from():
    """打开草稿用的表单要跟模板来源一致，而且**不接受调用方传 URL**。

    实测（2026-09-15）：同一条纸盒草稿，`popular/publish.htm?draftId=` 打开是
    **另一套属性**（7 项、编号 7869/3310/3035…），`industry/publish.htm?draftId=`
    才是模板对应的那 20 项（894/5870…）。用错了，属性就"页面上找不到"，
    而**页面上的类目显示是对的**，光看类目根本发现不了。
    """
    from app.services.listing_browser import drivers

    assert drivers.draft_url("industry/publish.htm", "d1") == (
        "https://offer-new.1688.com/industry/publish.htm?draftId=d1")
    assert drivers.draft_url("processing/publish.htm", "d1") == (
        "https://offer-new.1688.com/processing/publish.htm?draftId=d1")
    # 没有模板来源时退回原来的默认，老行为不变
    assert drivers.draft_url(None, "d1") == drivers.DRAFT_URL.format(draft_id="d1")

    # 只收"像表单路径"的东西：不能借这个参数把 operator=new 或整条外站地址塞进来
    for hostile in ("popular/publish.htm?operator=new",
                    "https://evil.example.com/x.htm",
                    "../../etc/passwd",
                    "http://x.htm",
                    ""):
        assert drivers.draft_url(hostile, "d1") == drivers.DRAFT_URL.format(draft_id="d1"), (
            f"{hostile!r} 不该被接受")


def test_category_attribute_catalog_comes_from_the_platform_template(tmp_path):
    """属性清单要能从只读接口拿到，而且**选项只来自平台**。

    这张清单是"我读平台、你点选"里"读"的那一半：界面拿它把 20 项属性渲染成下拉，
    而不是让人手打。手打错一个词平台可能照样收下，但买家按属性筛选时搜不到你 ——
    等于花钱买了个搜不到的属性。所以清单里必须带平台给的可选值。
    """
    from fastapi.testclient import TestClient

    with TestClient(build_app(tmp_path)) as client:
        body = client.get(
            "/api/listing-browser/category-attributes",
            params={"category_name": "包装 > 纸类包装容器 > 纸盒"},
        ).json()
        assert body["found"] is True
        assert len(body["attributes"]) == 20
        # 纸盒这类目平台**一项必填都没有** —— 所以"留空"是合理状态，不是没填完
        assert not any(item["required"] for item in body["attributes"])
        craft = next(item for item in body["attributes"] if item["name"] == "工艺")
        assert len(craft["options"]) > 50, "工艺的候选值要带出来"
        assert craft["free_input"] is True
        logo = next(item for item in body["attributes"] if item["name"] == "是否可印logo")
        assert logo["options"] == ["是", "否"]
        assert logo["free_input"] is False, "只能选的项界面要做成下拉"

        # 没读过的类目：如实说"没有清单"，不是报错 —— 界面据此提示去页面上读一次
        unknown = client.get(
            "/api/listing-browser/category-attributes",
            params={"category_name": "包装 > 没读过的类目"},
        ).json()
        assert unknown == {"found": False, "category_name": "包装 > 没读过的类目",
                           "attributes": []}


def test_the_plan_carries_the_catalog_even_when_no_attribute_was_given(tmp_path):
    """没填任何属性时，计划里也要有清单 —— 否则界面没法把属性列出来让人点。

    这是实测暴露过的坑：模板原来只在"调用方给了属性值"时才去取，
    于是界面永远拿不到清单，只能让人手打。
    """
    service = ListingBrowserService(Settings(tmp_path))
    plan = service.plan("pilot", BrowserRunInput(**_create_payload()))
    assert plan["category_attributes"] == [], "没给值就不该有要写的条目"
    assert len(plan["attribute_catalog"]) == 20, "清单本身要在"
    assert plan["category_template"]["attribute_count"] == 20


def test_http_status_plan_and_gated_run(tmp_path):
    from fastapi.testclient import TestClient

    with TestClient(build_app(tmp_path)) as client:
        status = client.get("/api/listing-browser/status").json()
        assert status["driver"] == "offline"
        assert status["draft_id"] == "6aa66093e4b0b49e2e8873c4"
        assert status["cdp_port"] == 0

        plan = client.post("/api/listing-browser/plan", json=draft_payload()).json()
        assert plan["draft_id"] == "6aa66093e4b0b49e2e8873c4"
        assert plan["save_draft"] is False
        assert isinstance(plan["steps"], list) and "save_draft" in plan["steps"]

        # 没有确认单 → 拒绝执行
        gate = client.post("/api/listing-browser/runs", json=draft_payload())
        assert gate.status_code == 409
        assert gate.json()["error"]["code"] == "confirmation_required"

        # 申请 + 通过 → 执行
        body, card = apply_and_approve(client, draft_payload())
        created = client.post("/api/listing-browser/runs", json=body)
        assert created.status_code == 202, created.text
        run_id = created.json()["run_id"]
        assert created.json()["confirmation_id"] == card["confirmation_id"]

        for _ in range(100):
            receipt = client.get(f"/api/listing-browser/runs/{run_id}").json()
            if receipt["status"] != "RUNNING":
                break
            time.sleep(0.05)
        assert receipt["status"] == "BLOCKED"   # offline 驱动：不碰草稿
        assert receipt["browser_executed"] is False
        assert receipt["published"] is False
        assert "publish" not in [step["name"] for step in receipt["steps"]]
        # 执行回执必须能对上那张审批单：这条断言挡的是"后台线程整条写回台账时把
        # confirmation_id 覆盖掉"这类问题。
        assert receipt["confirmation_id"] == card["confirmation_id"]

        replay = client.post("/api/listing-browser/runs", json=body)
        assert replay.status_code == 200
        assert replay.json()["run_id"] == run_id

        listed = client.get("/api/listing-browser/runs").json()["items"]
        assert len(listed) == 1
        assert client.get("/api/listing-browser/confirmations/latest").json()["confirmation_id"] == card["confirmation_id"]


def test_confirmation_must_match_the_content_being_executed(tmp_path):
    from fastapi.testclient import TestClient

    with TestClient(build_app(tmp_path)) as client:
        body, _card = apply_and_approve(client, draft_payload())

        # 拿别人通过的单去执行不同内容 → 拒绝
        tampered = {**body, "mapping": {**draft_payload()["mapping"], "stock": 999}}
        blocked = client.post("/api/listing-browser/runs", json=tampered)
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "confirmation_content_changed"

        # 未通过的单 → 拒绝
        pending = draft_payload(request_id="pending-1")
        requested = client.post("/api/listing-browser/requests", json=pending).json()
        not_yet = client.post("/api/listing-browser/runs", json={
            **pending, "confirmation_id": requested["confirmation_id"]})
        assert not_yet.status_code == 409
        assert not_yet.json()["error"]["code"] == "confirmation_not_approved"

        # 不存在的单 → 404
        ghost = client.post("/api/listing-browser/runs", json={
            **draft_payload(request_id="ghost-1"), "confirmation_id": "does-not-exist"})
        assert ghost.status_code == 404
        assert ghost.json()["error"]["code"] == "confirmation_not_found"


def test_http_gates_publish_behind_acknowledgement_and_approval(tmp_path):
    from fastapi.testclient import TestClient

    with TestClient(build_app(tmp_path)) as client:
        # 少一个确认字段就是 422：不能靠"只传 publish"就发出去
        assert client.post("/api/listing-browser/runs",
                           json={"request_id": "x", "publish": True}).status_code == 422
        # 存草稿必须确认"不会发布"
        assert client.post("/api/listing-browser/runs",
                           json={"request_id": "x", "save_draft": True}).status_code == 422
        # 两个确认都给了，也过不了审批门 —— 发布路径再新，也不绕过"必须有一张已通过的确认单"
        gated = client.post("/api/listing-browser/runs", json={
            "request_id": "pub-1", "draft_id": "draft-1",
            "publish": True, "acknowledge_publish": True,
        })
        assert gated.status_code == 409
        assert gated.json()["error"]["code"] == "confirmation_required"
        assert client.post("/api/listing-browser/requests",
                           json={"request_id": "x", "confirmation_id": "  "}).status_code == 422
        missing = client.get("/api/listing-browser/runs/does-not-exist")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "run_not_found"
        assert client.get("/api/listing-browser/runs/nope/evidence/x.png").status_code == 404


def test_confirmation_summary_tells_the_truth_about_publishing(tmp_path):
    """审批单摘要必须和真实意图一致 —— 审批人是照着它点的"通过"。

    原来这里写死了"不会发布"。开了发布开关之后那句话就是假的，
    等于让人批了一件别的事。
    """
    from fastapi.testclient import TestClient

    from app.domain.models import ConfirmationRequest

    app = build_app(tmp_path)
    with TestClient(app) as client:
        plain = client.post("/api/listing-browser/requests", json={
            "request_id": "req-plain", "draft_id": "draft-1"}).json()
        publishing = client.post("/api/listing-browser/requests", json={
            "request_id": "req-pub", "draft_id": "draft-1",
            "publish": True, "acknowledge_publish": True}).json()

        assert plain["plan"]["publish"] is False
        assert publishing["plan"]["publish"] is True
        # 指纹不同：批了"只写草稿"不能执行成"发布"
        assert plain["request_fingerprint"] != publishing["request_fingerprint"]

        with app.state.session_factory() as session:
            plain_item = session.get(ConfirmationRequest, plain["confirmation_id"])
            publish_item = session.get(ConfirmationRequest, publishing["confirmation_id"])
            assert "不会发布" in plain_item.summary
            assert "会点击「我要发布」" in publish_item.summary
            assert "不会发布" not in publish_item.summary


# ------------------------------------------------- 资料接线（P0）与任务/审批（P1）


def test_material_binding_supplies_draft_and_mapping_without_manual_input(tmp_path):
    service = ListingBrowserService(Settings(tmp_path))
    payload = BrowserRunInput(request_id="auto-1")          # 什么都不填
    plan = service.plan("pilot", payload)

    assert plan["draft_id"] == "6aa66093e4b0b49e2e8873c4"    # 来自 platform-binding.json
    assert plan["category_id"] == "122962005"
    assert plan["mapping"]["color_spec"] == "青绿色"          # 来自人工确认过的 field_map
    assert plan["mapping"]["weight_g"] == 300
    assert plan["mapping"]["price"] == "19.90"               # 来自 product.json 的 skus
    assert plan["mapping"]["stock"] == 10
    assert plan["blocked_reasons"] == []
    assert set(plan["mapping_from_material"]) >= {"price", "stock", "color_spec"}
    assert plan["mapping_overridden"] == []


def test_request_mapping_overrides_the_material(tmp_path):
    service = ListingBrowserService(Settings(tmp_path))
    payload = BrowserRunInput(request_id="override-1", mapping={"stock": 77, "price": "88.00"})
    plan = service.plan("pilot", payload)

    assert plan["mapping"]["stock"] == 77
    assert plan["mapping"]["price"] == "88.00"
    assert plan["mapping"]["color_spec"] == "青绿色"          # 未覆盖的仍来自资料
    assert set(plan["mapping_overridden"]) == {"stock", "price"}


def test_price_tiers_go_through_the_ladder_not_the_old_price_box(tmp_path, patched_build):
    """工业品类目（纸包装）那张现货表单**没有「可售数量」这一栏**。

    它的价格是「购买数量 → 单价」阶梯表 —— 也正是"1000 件起、量大价优"该表达的地方。
    给了阶梯就必须走阶梯，不能掉回老的「单价 + 可售数量」写法：后者在这张表单上
    找不到元素，会把整次运行拖成失败。
    """
    service = ListingBrowserService(Settings(tmp_path))
    driver = patched_build(FakeDriver("draft-1"))
    driver.price_ladder_readback = [["1000", "2.8"], ["5000", "2.2"]]

    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1",
        mapping={"price": "2.80", "stock": 1000,
                 "price_tiers": [{"quantity": 1000, "price": "2.80"},
                                 {"quantity": 5000, "price": "2.20"}]})))
    done = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in done["steps"]}
    assert steps["single_sku"]["status"] == "passed"
    assert "1000 件 → 2.80" in steps["single_sku"]["detail"]
    assert "5000 件 → 2.20" in steps["single_sku"]["detail"]
    assert "write_price_ladder" in driver.calls
    assert "write_sku" not in driver.calls, "给了阶梯就不该再走老的单价/数量写入"
    # 数量与价格是**成对**传下去的，不能只传价格
    assert driver.price_ladder == [{"quantity": 1000, "price": "2.80"},
                                   {"quantity": 5000, "price": "2.20"}]
    # 平台会把 2.80 归一成 2.8：比对要按十进制，不能按字符串
    assert steps["compare"]["status"] == "passed"
    assert done["price_ladder_readback"] == [["1000", "2.8"], ["5000", "2.2"]]


def test_a_price_ladder_supresses_the_stock_comparison(tmp_path, patched_build):
    """写过阶梯就不要再比「可售数量」。

    工业品那张表单上没有这一栏，`sku_inputs` 读出来的第 0 项在真实页面上是
    `'1'`（阶梯里的购买数量），语义完全不是库存。拿它去比会**每次运行都稳定报一条
    假差异**，而"永远在报警的证据"等于没有证据 —— 真人很快就会开始无视这个步骤。
    """
    service = ListingBrowserService(Settings(tmp_path))
    driver = patched_build(FakeDriver("draft-1"))
    driver.price_ladder_readback = [["1000", "2.80"]]
    # 假驱动读回的 sku_inputs 是 ['30', '', '']（照抄真实页面的形状），
    # 与 stock=1000 对不上 —— 但它在阶梯表单上根本不是库存。
    driver.draft_id = "draft-1"

    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1",
        mapping={"price": "2.80", "stock": 1000,
                 "price_tiers": [{"quantity": 1000, "price": "2.80"}]})))
    done = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in done["steps"]}
    assert steps["compare"]["status"] == "passed", steps["compare"]["detail"]


def test_stock_is_still_compared_when_there_is_no_ladder(tmp_path, patched_build):
    """反过来：没有阶梯时，「可售数量」照旧要核 —— 别把上面那条放宽成了不再核对。"""
    service = ListingBrowserService(Settings(tmp_path))
    patched_build(FakeDriver("draft-1"))

    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", mapping={"price": "2.80", "stock": 9999})))
    done = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in done["steps"]}
    assert steps["compare"]["status"] == "failed"
    assert "可售数量读回为 '30'" in (steps["compare"]["detail"] or "")


def test_price_tiers_must_increase_and_carry_two_decimals():
    """档位顺序与精度在**契约层**就拦住：调换两档会让阶梯价整体写反。"""
    FieldMapping(price_tiers=[{"quantity": 1000, "price": "2.80"},
                              {"quantity": 5000, "price": "2.20"}])

    with pytest.raises(ValueError):
        FieldMapping(price_tiers=[{"quantity": 1000, "price": "2.80"},
                                  {"quantity": 1000, "price": "2.20"}])  # 数量重复
    with pytest.raises(ValueError):
        FieldMapping(price_tiers=[{"quantity": 5000, "price": "2.20"},
                                  {"quantity": 1000, "price": "2.80"}])  # 递减
    with pytest.raises(ValueError):
        FieldMapping(price_tiers=[{"quantity": 1000, "price": "2.8"}])   # 少一位小数


def test_a_form_without_a_ladder_falls_back_to_the_old_writer(tmp_path, patched_build):
    """消费品那张表单没有阶梯表 —— 不该因此把运行判失败，而是换回老的写法。"""
    from app.services.listing_browser.drivers import FormFieldMissing

    service = ListingBrowserService(Settings(tmp_path))
    driver = patched_build(FakeDriver("draft-1"))

    def no_ladder(tiers):
        driver.calls.append("write_price_ladder")
        raise FormFieldMissing("这张表单上没有「购买数量 → 单价」阶梯表")

    driver.write_price_ladder = no_ladder

    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1",
        mapping={"price": "19.90", "stock": 30,
                 "price_tiers": [{"quantity": 1000, "price": "19.90"}]})))
    done = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in done["steps"]}
    assert "write_price_ladder" in driver.calls
    assert "write_sku" in driver.calls, "没有阶梯表就该回落到老的单价/数量写入"
    assert steps["single_sku"]["status"] in ("passed", "skipped")


def test_delivery_time_is_only_a_step_when_the_caller_chooses_one(tmp_path, patched_build):
    """发货时间由人给，不给就没有这一步 —— 它不该在回执里显示成"跳过了一件该做的事"。

    平台要求它是必填（"第1行的发货时间为必填项"），但它是**商家对买家的承诺**，
    执行器不提供默认值。给不给值这件事本身就是调用方的决定。
    """
    service = ListingBrowserService(Settings(tmp_path))
    driver = patched_build(FakeDriver("draft-1"))

    # 不给值：整份回执里不该出现这一步
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    done = wait_for_finish(service, receipt["run_id"])
    assert "delivery_time" not in {step["name"] for step in done["steps"]}
    assert not any(call.startswith("write_delivery_time") for call in driver.calls)

    # 给了值：成为独立一步，并真的传下去
    driver.delivery_time_missing = False
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        request_id="run-2", draft_id="draft-1",
        mapping={"delivery_time": "48小时发货"})))
    done = wait_for_finish(service, receipt["run_id"])
    steps = {step["name"]: step for step in done["steps"]}
    assert steps["delivery_time"]["status"] == "passed"
    assert "48小时发货" in steps["delivery_time"]["detail"]
    assert "write_delivery_time:48小时发货" in driver.calls
    # 顺序：紧跟价格数量，在件重尺与比对之前
    names = [step["name"] for step in done["steps"]]
    assert names.index("single_sku") < names.index("delivery_time") < names.index("dimensions")


def test_delivery_time_must_be_one_of_the_platform_options():
    """值必须在平台给出的选项里：自由填一个平台不认的值，写页面时什么都不会发生。"""
    FieldMapping(delivery_time="48小时发货")     # 合法
    FieldMapping(delivery_time=None)             # 不给值也是合法的

    for bad in ("明天发", "48小时", "当天发货"):
        with pytest.raises(ValueError):
            FieldMapping(delivery_time=bad)
    with pytest.raises(ValueError):
        FieldMapping(delivery_time="   ")        # 空白不是"不给值"


def test_option_reading_covers_both_design_systems():
    """页面上的下拉有**两套设计系统**，读选项必须两套都认。

    实测（2026-09-15 真机跑「新建草稿」）：这张表单上的「买家保障发货时间」是
    **Ant Design** 的下拉（`.ant-select-item-option`），而读选项只认 Next 的
    `li.next-menu-item` —— 于是页面上明明有 11 个选项（含 `48小时发货`），
    执行器一个都读不到，如实报"下拉里找不到"，**不点**。
    读不到就不点是**对的**（硬点一个不存在的选项只会留下一条假记录），
    但"读不到"本身不该发生：这一项是发布前的必填项（平台原文"第1行的发货时间为必填项"）。

    这里锁的是"两套都要认"这件事本身 —— 它是纯字符串脚本，没有别的办法在
    单测里验；漏掉哪一套，真机上就会静默退回"找不到这一项"。
    """
    from app.services.listing_browser import drivers

    scripts = {
        "选项列表": drivers.ATTR_OPTIONS,
        "选项定位": drivers.attr_option_finder("48小时发货"),
    }
    for name, script in scripts.items():
        assert "li.next-menu-item" in script, f"{name}丢了 Next 那一套"
        assert ".ant-select-item-option" in script, f"{name}不认 Ant Design 那一套"
        assert ".ant-select-dropdown" in script, f"{name}没找 Ant Design 的浮层"


def test_attributes_are_resolved_by_name_on_the_page_not_by_template_id():
    """写入类目属性按**页面上的名字**解析编号，不信模板里那个编号。

    实测（2026-09-15）：模板里的「工艺=894」是在**新建商品**那张表单上读的；
    而打开一条已保存草稿的那张页面**根本没有 894、也没有"工艺"这一项** ——
    它只有 `是否进口 / 加工定制 / 用途 / 纸盒类型 / 品牌 / 误差 / 内径` 七项。
    编号跨表单不通用，**名称才通用**。所以：
      * 名称在页面上 → 用**页面上**的编号写（不是模板里那个）；
      * 名称不在页面上 → 记 blocked（不是 failed），并把这张表单能填的列出来。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-x")
    driver._page = StubPageSession
    # 页面上的名字**是带必填星号的**（`*品牌`）—— 那种情况下也必须能匹配上"品牌"。
    # 实测踩过：没剥星号时，报的竟是"这张表单上没有「品牌」"，而它明明就在页面上。
    driver.read_attribute_catalog = lambda: [
        {"id": "2176", "name": "*品牌", "required": True, "control": "input", "current": ""},
        {"id": "3035", "name": "*误差", "required": True, "control": "input", "current": ""},
    ]
    asked: list[str] = []

    def fake_read(prop_id):
        asked.append(prop_id)
        return "" if len(asked) == 1 else "厂家品牌"

    driver.read_attribute = fake_read
    driver._set_attribute = lambda session, prop_id, value: None

    result = driver.write_category_attributes([
        {"id": "894", "name": "工艺", "value": "烫金"},
        # 故意给一个与页面对不上的模板编号：写进去必须用页面上的 2176
        {"id": "999999", "name": "品牌", "value": "厂家品牌"},
    ])

    # 一条成、一条"这表单没这栏" → warn（部分成功）。**不是 failed** —— 执行没问题，
    # 是模板与表单对不上；也不是 blocked，因为确实写进去了一条。
    assert result["status"] == "warn", result["detail"]
    assert "这张表单上没有「工艺」这一项" in result["detail"]
    assert "品牌=厂家品牌" in result["written"]
    assert asked == ["2176", "2176"], "要用页面上的编号读回核对"
    # 2026-09-17：生产代码把「能填的清单」升级成了**带项数的完整清单**
    # （「这张表单共有 N 项属性，能填的是：…」），断言跟着升，并**顺便把项数钉住** ——
    # 否则「带项数」这个改进会悄悄退回去（这正是当初 `available[:12]` 那个坑的反面）。
    assert "这张表单共有 2 项属性，能填的是：品牌 / 误差" in result["detail"], \
        "要告诉人这张表单有什么、以及一共有几项"
    assert [item["name"] for item in result["catalog_observed"]] == ["品牌", "误差"]

    # 全都没写成、且原因全是"这表单没这栏" → blocked
    asked.clear()
    blocked = driver.write_category_attributes([
        {"id": "894", "name": "工艺", "value": "烫金"},
    ])
    assert blocked["status"] == "blocked"
    # 同上：全部没写成时，更要让人一眼看到「这表单本来有什么、有几项」。
    assert "这张表单共有 2 项属性，能填的是：品牌 / 误差" in blocked["detail"], \
        "blocked 时同样要说清这张表单有什么"


def test_draft_attributes_are_read_from_the_draft_page(tmp_path, patched_build):
    """`/draft-attributes` 读的是**那条草稿那张页面**，不是磁盘上的类目模板。

    实测（2026-09-15）：模板里 20 项（工艺=894、是否可印logo=5870…），
    而草稿页上只有 7 项（是否进口/加工定制/用途/纸盒类型/品牌/误差/内径）。
    界面拿模板去显示，就是在让人填平台根本不认的东西 —— 所以必须能读页面。
    """
    from fastapi.testclient import TestClient

    driver = patched_build(FakeDriver("draft-9"))
    driver.read_attribute_catalog = lambda: [
        {"id": "2176", "name": "品牌", "required": True, "control": "input", "current": ""},
        {"id": "7869", "name": "是否进口", "required": True, "control": "select", "current": "否"},
    ]

    with TestClient(build_app(tmp_path, port=9222)) as client:
        body = client.get("/api/listing-browser/draft-attributes",
                          params={"draft_id": "draft-9"}).json()

    assert body["draft_id"] == "draft-9"
    assert [item["name"] for item in body["attributes"]] == ["品牌", "是否进口"]
    assert body["attributes"][0]["required"] is True
    assert body["attributes"][1]["control"] == "select"
    assert body["attributes"][1]["current"] == "否"
    # 只读：不该发生任何写入
    assert not any(call.startswith(("upload:", "save", "publish")) for call in driver.calls)

    with TestClient(build_app(tmp_path, port=9222)) as client:
        missing = client.get("/api/listing-browser/draft-attributes",
                             params={"draft_id": ""})
        assert missing.status_code == 422
        assert missing.json()["error"]["code"] == "draft_id_required"


def test_draft_attribute_options_are_read_by_opening_each_dropdown(tmp_path, patched_build):
    """可选值要能读回来，而且**只点开、不设值**。

    为什么要读：平台对属性只认它给的词（实测草稿的「品牌」是可搜索的品牌库，
    写自由文本会被拒）。读回来界面才能做成真下拉，而不是让人对着输入框猜。

    代价是"要逐个点开下拉" —— 属于交互，所以只在用户显式触发时跑、读完立刻收起；
    某一项读不到就如实报空 + 说明，**不编一个列表出来**。
    """
    from fastapi.testclient import TestClient

    driver = patched_build(FakeDriver("draft-9"))
    driver.read_attribute_catalog = lambda: [
        {"id": "7869", "name": "是否进口", "required": True, "control": "select", "current": ""},
        {"id": "2176", "name": "品牌", "required": True, "control": "input", "current": ""},
    ]
    asked: list[str] = []

    def fake_options(prop_id):
        asked.append(prop_id)
        return ["是", "否"] if prop_id == "7869" else []

    driver.read_attribute_options = fake_options

    with TestClient(build_app(tmp_path, port=9222)) as client:
        body = client.get("/api/listing-browser/draft-attribute-options",
                          params={"draft_id": "draft-9"}).json()

    assert asked == ["7869", "2176"], "每一项都要点开读一次"
    assert body["attributes"]["是否进口"]["options"] == ["是", "否"]
    # 读不到候选的项：空列表 + 一句说明，绝不编
    assert body["attributes"]["品牌"]["options"] == []
    assert body["attributes"]["品牌"]["note"], "读不到要说清楚为什么"
    assert "打字才查" in body["attributes"]["品牌"]["note"], "说明要讲清是哪类控件"
    assert not any(call.startswith(("upload:", "save", "publish")) for call in driver.calls)


def test_a_rejected_value_is_blocked_but_a_broken_write_is_failed():
    """"值平台不认"记 blocked（换个人来定），"真写坏了"记 failed（该查执行器）。

    实测（2026-09-15）：给草稿的「品牌」填店铺名，而页面上的品牌是个**可搜索的
    品牌库组合框**，只认平台品牌 —— 值被拒。这类原来被判成 failed，
    会让人以为执行器坏了、跑去"再跑一次"；它真正需要的是**换一个平台认识的值**。
    反过来，"点了没反应 / 读回不一致"确实是执行问题，必须留 failed。
    """
    from app.services.listing_browser import drivers as D

    catalog = [{"id": "2176", "name": "品牌", "control": "input", "current": ""}]

    def build():
        driver = D.CdpBrowserDriver(9222, "draft-x")
        driver._page = StubPageSession
        driver.read_attribute_catalog = lambda: list(catalog)
        return driver

    # 1) 值不在平台选项里 → blocked
    driver = build()
    driver.read_attribute = lambda prop_id: ""
    driver._set_attribute = lambda session, prop_id, value: (_ for _ in ()).throw(
        D.AttributeValueRejected("选项里没有 '羊诚印刷'，读到的是：（没读到任何选项）"))
    blocked = driver.write_category_attributes([{"name": "品牌", "value": "羊诚印刷"}])
    assert blocked["status"] == "blocked", blocked["detail"]
    assert "选项里没有" in blocked["detail"]

    # 2) 点了但读回不一致 → failed（这是执行问题，不能被当成"策划问题"放过）
    driver = build()
    reads = iter(["", "别的值"])
    driver.read_attribute = lambda prop_id: next(reads, "别的值")
    driver._set_attribute = lambda session, prop_id, value: None
    failed = driver.write_category_attributes([{"name": "品牌", "value": "羊诚印刷"}])
    assert failed["status"] == "failed", failed["detail"]
    assert "不一致" in failed["detail"]


def test_a_form_without_a_delivery_table_is_blocked_not_failed(tmp_path, patched_build):
    """消费品那张表单没有发货时间表 —— 记 blocked（表单不匹配），不是 failed。"""
    service = ListingBrowserService(Settings(tmp_path))
    driver = patched_build(FakeDriver("draft-1"))
    driver.delivery_time_missing = True

    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        request_id="run-3", draft_id="draft-1",
        save_draft=True, acknowledge_no_publish=True,
        mapping={"delivery_time": "48小时发货"})))
    done = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in done["steps"]}
    assert steps["delivery_time"]["status"] == "blocked"
    assert "需要人工填" in steps["delivery_time"]["detail"]
    # 一张表单没有这一栏，不该把整次运行拖垮：后面的步骤照常走完
    assert steps["compare"]["status"] in ("passed", "failed")
    assert steps["save_draft"]["status"] == "passed"


def test_the_marked_main_image_wins_over_upload_order():
    """上传页让你"把某张设为第一张主图"，那个选择必须真的生效。

    实测过的 bug：上传接口把非主图照片标成 `role: "sku"`，而 `split_media` 原来是
    "按顺序取第一个非详情项" —— 于是你把第 3 张标成主图，实际用的是第 1 张，
    **界面上完全看不出来**（草稿里就是另一张图）。现在显式 main 优先。
    """
    from app.services.listing_browser.paths import split_media

    marked_third = [{"id": "a", "role": "sku"},
                    {"id": "b", "role": "sku"},
                    {"id": "c", "role": "main"}]
    main, detail = split_media(marked_third)
    assert main["id"] == "c", "标了 main 的那张才该被用"
    assert detail == []

    # 老资料的两种形态必须保持原样：只取第一条，不当成"没找到主图"
    assert split_media([{"id": "a", "role": "main"}])[0]["id"] == "a"
    assert split_media([{"id": "a"}, {"id": "b"}])[0]["id"] == "a"
    # 全是 sku（手工写的数据）也不能变成"没有主图"：退回第一条
    assert split_media([{"id": "a", "role": "sku"}])[0]["id"] == "a"

    # 详情图按资料顺序保留，且不参与主图竞争
    main, detail = split_media([{"id": "d1", "role": "detail"},
                                {"id": "m", "role": "main"},
                                {"id": "d2", "role": "detail"}])
    assert main["id"] == "m"
    assert [item["id"] for item in detail] == ["d1", "d2"]


def test_a_set_of_marked_main_images_all_get_written():
    """一组彩盒素材就是 5 张主图，5 张必须**全都**进草稿。

    实测过的 bug：上传接口只收一个下标，其余照片被标成 `role: "sku"`，
    而执行器只认 `main` / `detail` —— 于是"传 5 张只写进去 1 张"是**静默**发生的：
    计划里看不见，回执里也不提。现在主图是一组（平台 5 个位）。
    """
    from app.services.listing_browser.paths import split_media_many, PLATFORM_MAIN_SLOTS

    five = [{"id": f"upload-{n}", "role": "main"} for n in range(1, 6)]
    mains, detail, unused = split_media_many(five)
    assert [item["id"] for item in mains] == [f"upload-{n}" for n in range(1, 6)]
    assert detail == [] and unused == []

    # 顺序就是主图槽的顺序：第 1 张就是买家看到的首图，不能被重排。
    ordered = [{"id": "b", "role": "main"}, {"id": "a", "role": "main"}]
    assert [item["id"] for item in split_media_many(ordered)[0]] == ["b", "a"]

    # 平台只有 5 个位：多出来的**不算主图**，而且要能被上层报出来，
    # 不能默默塞进一个平台放不下的槽里。
    six = [{"id": f"m{n}", "role": "main"} for n in range(1, 7)]
    mains, _detail, _unused = split_media_many(six)
    assert len(mains) == PLATFORM_MAIN_SLOTS == 5
    assert [item["id"] for item in mains] == ["m1", "m2", "m3", "m4", "m5"]

    # 既不是 main 也不是 detail 的照片要**显式交出来**（上层负责说给用户听），
    # 而不是像以前那样直接从世界上消失。
    mixed = [{"id": "a", "role": "main"},
             {"id": "b", "role": "sku"},
             {"id": "c", "role": "detail"}]
    mains, detail, unused = split_media_many(mixed)
    assert [item["id"] for item in mains] == ["a"]
    assert [item["id"] for item in detail] == ["c"]
    assert [item["id"] for item in unused] == ["b"]

    # 老资料（没有任何 role）仍然是"第一条当主图"，行为不变。
    mains, detail, unused = split_media_many([{"id": "a"}, {"id": "b"}])
    assert [item["id"] for item in mains] == ["a"]
    assert detail == [] and unused == [{"id": "b"}]


def test_upload_marks_every_named_main_and_points_the_sku_at_the_first_one(tmp_path):
    """主图下标是一组：标了哪几张，草稿里就是哪几张，顺序也一样。"""
    from app.services.listing_browser.paths import split_media_many

    # 第 3 张和第 1 张被标成主图（顺序按人选：先 3 后 1）。
    media = [
        {"id": "upload-1", "role": "main", "original_name": "01.jpg"},
        {"id": "upload-2", "role": "sku", "original_name": "02.jpg"},
        {"id": "upload-3", "role": "main", "original_name": "03.jpg"},
    ]
    mains, _detail, unused = split_media_many(media)
    assert [item["id"] for item in mains] == ["upload-1", "upload-3"]
    assert [item["id"] for item in unused] == ["upload-2"]


def test_the_plan_says_which_photos_will_not_be_written(tmp_path):
    """没用上的照片必须出现在计划里 —— 静默丢数据是这次要修掉的东西。"""
    from app.services.listing_browser.paths import task_snapshot_provider
    from app.services.listing_browser.service import ListingBrowserService

    bundle_root = tmp_path / "bundles"
    (bundle_root / "b1" / "assets").mkdir(parents=True)
    digests = {}
    for ordinal in (1, 2):
        target = bundle_root / "b1" / "assets" / f"p{ordinal}.jpg"
        target.write_bytes(f"image-{ordinal}".encode())
        digests[f"assets/p{ordinal}.jpg"] = hashlib.sha256(
            target.read_bytes()).hexdigest()

    product = {
        "title": "彩盒",
        "media": [
            {"id": "m1", "role": "main", "path": "assets/p1.jpg", "original_name": "01.jpg"},
            {"id": "x1", "role": "sku", "path": "assets/p2.jpg", "original_name": "02.jpg"},
        ],
        "skus": [{"price": "2.80", "stock": 10}],
        "platform_binding": {"draft_id": "draft-1", "category_name": "包装 > 纸类包装容器 > 纸盒"},
    }

    class FakeStore:
        bundle_root = tmp_path / "bundles"

        def get_task(self, owner_id, task_id):
            return {"bundle_id": "b1", "snapshot": json.dumps(product, ensure_ascii=False)}

        def get_bundle(self, owner_id, bundle_id):
            return {"id": "b1", "files": [
                {"relative_path": path, "sha256": digest}
                for path, digest in digests.items()
            ]}

    service = ListingBrowserService(
        Settings(tmp_path), snapshot_provider=task_snapshot_provider(FakeStore()))
    plan = service.plan("pilot", BrowserRunInput(request_id="r1", task_id="t1"))

    assert [Path(item["path"]).name for item in plan["main_images"]] == ["p1.jpg"]
    # `02.jpg` 既不是主图也不是详情图 → 一定会被写出来，不能静默消失。
    assert plan["media_not_written"] == ["02.jpg"]


def test_fingerprint_changes_when_any_written_value_changes(tmp_path):
    service = ListingBrowserService(Settings(tmp_path))
    base = BrowserRunInput(request_id="fp-1", draft_id="draft-1")
    changed = BrowserRunInput(request_id="fp-1", draft_id="draft-1", mapping={"stock": 5})

    first, _ = service.fingerprint_for("pilot", base)
    second, _ = service.fingerprint_for("pilot", changed)
    assert first != second
    assert first == service.fingerprint_for("pilot", base)[0]
    # 只改请求编号不影响指纹：内容才是被审批的对象
    assert first == service.fingerprint_for(
        "pilot", BrowserRunInput(request_id="fp-2", draft_id="draft-1"))[0]


def test_requests_creates_a_task_and_a_high_risk_confirmation(tmp_path):
    from fastapi.testclient import TestClient

    app = build_app(tmp_path)
    with TestClient(app) as client:
        card = client.post("/api/listing-browser/requests", json=draft_payload()).json()
        assert card["status"] == "pending"

        from app.domain.models import ConfirmationRequest, Task
        with app.state.session_factory() as session:
            item = session.get(ConfirmationRequest, card["confirmation_id"])
            task = session.get(Task, card["task_id"])
            assert item.action_type == "write_platform_draft"
            assert str(item.risk_level) == "high"
            assert "不会发布" in item.summary
            assert task.user_id == "pilot"
            assert task.status.value == "waiting_confirmation"
            assert item.payload_json["plan"]["draft_id"] == "6aa66093e4b0b49e2e8873c4"


def test_requests_refuses_a_plan_with_blocked_reasons(tmp_path):
    from fastapi.testclient import TestClient

    with TestClient(build_app(tmp_path)) as client:
        # 草稿编号给成空白值走校验，这里用一个必然解析不到草稿的组合
        payload = {**draft_payload(), "draft_id": "unknown-draft-xxx"}
        payload["task_id"] = "missing-task"
        response = client.post("/api/listing-browser/requests", json=payload)
        assert response.status_code in (404, 409)
        assert response.json()["error"]["code"] in ("task_not_found", "plan_blocked")




def test_evidence_only_serves_png_from_the_run_directory(tmp_path):
    from fastapi.testclient import TestClient

    app = build_app(tmp_path)
    with TestClient(app) as client:
        service = app.state.listing_browser_service
        run_dir = service.ledger.evidence_dir("pilot", "run-1")
        (run_dir / "01-页面已读取.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (run_dir / "notes.txt").write_text("x", encoding="utf-8")

        ok = client.get("/api/listing-browser/runs/run-1/evidence/01-页面已读取.png")
        assert ok.status_code == 200
        assert ok.headers["content-type"] == "image/png"
        assert ok.headers["x-content-type-options"] == "nosniff"
        assert client.get("/api/listing-browser/runs/run-1/evidence/notes.txt").status_code == 415
        assert client.get("/api/listing-browser/runs/run-1/evidence/....png").status_code == 404


# --------------------------------------------------------------- detail images


def _detail_snapshot(tmp_path: Path, count: int = 3) -> dict:
    """造一份带详情图素材的资料快照。"""
    items = []
    for index in range(count):
        path = tmp_path / f"detail-{index + 1:02d}.jpg"
        path.write_bytes(b"not-a-real-image")
        items.append({"path": str(path), "sha256": None})
    return {
        "draft_id": "draft-1", "category_id": "122962005", "title": "标题",
        "main_image_path": None, "main_image_sha256": None,
        "detail_images": items, "material_verified": False,
    }


def _use_snapshot(monkeypatch, snapshot: dict) -> None:
    monkeypatch.setattr(
        "app.services.listing_browser.service.ListingBrowserService._snapshot",
        lambda self, owner, task: (snapshot, []),
    )


def test_detail_images_are_uploaded_in_material_order(tmp_path, patched_build, monkeypatch):
    """详情页是连屏长图，**顺序就是版面顺序** —— 上传顺序必须和资料一致，
    顺序乱了等于把详情页拼错。"""
    driver = patched_build(FakeDriver("draft-1"))
    _use_snapshot(monkeypatch, _detail_snapshot(tmp_path, 3))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["detail_image"]["status"] == "passed"
    upload = next(call for call in driver.calls if call.startswith("detail_upload:"))
    assert upload == "detail_upload:detail-01.jpg,detail-02.jpg,detail-03.jpg"
    # 前后图数写进回执：详情内容插进去之后平台上没有"撤销"。
    assert receipt["detail_images"] == {
        "mode": "keep", "requested": 3, "inserted": 3,
        "before_image_count": 0, "after_image_count": 3, "batches": 1,
    }


def test_detail_step_is_skipped_when_material_has_no_detail_images(tmp_path, patched_build):
    """资料里没有 role=detail 的素材：记 skipped 并说明，而不是报成"已上传"。"""
    driver = patched_build(FakeDriver("draft-1"))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["detail_image"]["status"] == "skipped"
    assert "role=detail" in steps["detail_image"]["detail"]
    assert not any(call.startswith(("detail_upload", "detail_skip")) for call in driver.calls)
    # 没有详情图素材不是失败。整体仍是 PARTIAL，因为类目属性按红线保持人工确认。
    assert receipt["status"] == "PARTIAL"


def test_existing_detail_content_is_left_alone_by_default(tmp_path, patched_build, monkeypatch):
    """默认 keep：详情区已经有图就一个字都不动。

    详情内容就是若干 `<img>` 拼成的 HTML，重跑一次就会把整组图叠第二遍 ——
    而"已经插进去了"这件事在平台侧抹不回去。这是这一步最贵的错误。
    """
    driver = patched_build(FakeDriver("draft-1", detail_image_count=14))
    _use_snapshot(monkeypatch, _detail_snapshot(tmp_path, 14))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["detail_image"]["status"] == "skipped"
    assert "14" in steps["detail_image"]["detail"]
    assert receipt["detail_images"]["inserted"] == 0
    assert not any(call.startswith("detail_upload") for call in driver.calls)


def test_appending_detail_images_must_be_asked_for(tmp_path, patched_build, monkeypatch):
    driver = patched_build(FakeDriver("draft-1", detail_image_count=14))
    _use_snapshot(monkeypatch, _detail_snapshot(tmp_path, 2))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1", detail_image_mode="append",
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["detail_image"]["status"] == "passed"
    assert receipt["detail_images"]["before_image_count"] == 14
    assert receipt["detail_images"]["after_image_count"] == 16


def test_detail_hash_mismatch_refuses_upload(tmp_path, patched_build, monkeypatch):
    """哈希对不上说明文件被换过：宁可不传，也不要往详情区插一组来源不明的图。"""
    snapshot = _detail_snapshot(tmp_path, 2)
    snapshot["detail_images"][1]["sha256"] = "0" * 64
    driver = patched_build(FakeDriver("draft-1"))
    _use_snapshot(monkeypatch, snapshot)
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["detail_image"]["status"] == "blocked"
    assert "哈希" in steps["detail_image"]["detail"]
    assert not any(call.startswith("detail_upload") for call in driver.calls)


def test_shortfall_in_detail_images_is_not_reported_as_a_pass(tmp_path, patched_build, monkeypatch):
    """驱动说插进去了、页面图数没涨 —— 必须报失败。详情页图少几屏客户看得出来。"""
    driver = patched_build(FakeDriver("draft-1", detail_upload_result={
        "status": "failed",
        "detail": "请求插入 3 张，但详情区图数 0 → 1，差 2 张",
        "uploaded": 1, "chunks": 1,
        "before": {"image_count": 0}, "after": {"image_count": 1},
    }))
    _use_snapshot(monkeypatch, _detail_snapshot(tmp_path, 3))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(draft_id="draft-1")))
    receipt = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in receipt["steps"]}
    assert steps["detail_image"]["status"] == "failed"
    assert receipt["status"] == "FAILED"


def test_request_paths_override_material_and_missing_files_are_dropped(
    tmp_path, patched_build, monkeypatch,
):
    explicit = tmp_path / "mine.jpg"
    explicit.write_bytes(b"x")
    driver = patched_build(FakeDriver("draft-1"))
    _use_snapshot(monkeypatch, _detail_snapshot(tmp_path, 3))
    service = service_for(tmp_path, driver)
    receipt, _ = service.create_run("pilot", BrowserRunInput(**draft_payload(
        draft_id="draft-1",
        detail_image_paths=[str(explicit), str(tmp_path / "gone.jpg")],
    )))
    receipt = wait_for_finish(service, receipt["run_id"])

    upload = next(call for call in driver.calls if call.startswith("detail_upload:"))
    assert upload == "detail_upload:mine.jpg"
    # 文件不存在要说明，不能悄悄少传一张当没事
    assert any("详情图有 1 个文件不存在" in reason
               for reason in receipt["plan"]["blocked_reasons"])


def test_detail_paths_reject_blanks_and_duplicates():
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="d", detail_image_paths=["a.jpg", "   "])
    with pytest.raises(ValueError):
        BrowserRunInput(request_id="d", detail_image_paths=["a.jpg", "a.jpg"])
    assert BrowserRunInput(request_id="d").detail_image_mode == "keep"


def test_switching_detail_mode_or_images_changes_the_approval(tmp_path):
    """审批绑的是内容指纹：把「不动详情区」改成「追加」、或者换一组图，
    都必须换一个指纹 —— 审批了 A 不能执行成 B。"""
    service = ListingBrowserService(Settings(tmp_path))
    base = {"request_id": "detail", "draft_id": "draft-1"}
    first, _ = service.fingerprint_for("pilot", BrowserRunInput(**base))
    append, _ = service.fingerprint_for(
        "pilot", BrowserRunInput(**base, detail_image_mode="append"))
    assert first != append

    left = tmp_path / "left.jpg"
    right = tmp_path / "right.jpg"
    left.write_bytes(b"left")
    right.write_bytes(b"right")
    left_digest, _ = service.fingerprint_for(
        "pilot", BrowserRunInput(**base, detail_image_paths=[str(left)]))
    right_digest, _ = service.fingerprint_for(
        "pilot", BrowserRunInput(**base, detail_image_paths=[str(right)]))
    assert left_digest != right_digest


# ------------------------------------------- detail images: the real driver side


def _fast_settle(driver) -> None:
    """把"等详情内容稳定"的节奏调快 —— 真实节奏是 3 次 × 1.5 秒，用例没必要白等。"""
    driver.detail_settle_reads = 2
    driver.detail_settle_interval = 0.01


def test_detail_baseline_waits_out_the_async_load():
    """重载后详情区先"空"再被填上，空的那一瞬间读基线会得出"没有内容"这个假事实。

    实测时间线：重载后 2 秒预览里一屏都没有，4 秒时出现 15 屏。
    keep 若据此判定"可以插"，就会往一个已经有内容的详情页里又插一整组 ——
    而详情内容叠上去，平台侧抹不回来。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = object()
    driver.detail_settle_reads = 3
    driver.detail_settle_interval = 0.01
    timeline = [0, 0, 15, 15, 15]

    driver.detail_image_state = lambda: {
        "image_count": timeline.pop(0) if timeline else 15}

    settled = driver.wait_for_detail_settled(timeout=5)
    assert settled["image_count"] == 15   # 没有被"空"那一瞬间骗到


def test_detail_baseline_does_not_stall_on_a_genuinely_empty_draft():
    """真的空草稿要尽快返回，不能把超时耗满。"""
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = object()
    driver.detail_settle_reads = 3
    driver.detail_settle_interval = 0.01
    reads = {"n": 0}

    def state():
        reads["n"] += 1
        return {"image_count": 0}

    driver.detail_image_state = state
    settled = driver.wait_for_detail_settled(timeout=10)

    assert settled["image_count"] == 0
    assert reads["n"] == 3      # 读到稳定就停，不是一直读


def test_real_driver_keep_mode_never_opens_the_picker():
    """真实驱动侧的同一条红线：详情区已有内容时连弹层都不打开。"""
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = object()
    driver.detail_image_state = lambda: {"image_count": 14, "editor_image_count": 14,
                                         "preview_screen_count": 14}
    opened: list = []
    driver._insert_detail_chunk = lambda session, chunk: opened.append(list(chunk))

    result = driver.upload_detail_images([Path("a.jpg")], mode="keep")
    assert result["status"] == "skipped"
    assert result["uploaded"] == 0
    assert opened == []


def test_real_driver_reports_a_shortfall_instead_of_passing():
    """页面图数没涨就不是通过 —— 不能因为弹层关掉了就算成功。"""
    from app.services.listing_browser.drivers import CdpBrowserDriver

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = StubPageSession()
    _fast_settle(driver)
    driver.detail_settle_timeout = 0.05
    driver.detail_image_state = lambda: {"image_count": 0}
    driver._insert_detail_chunk = lambda session, chunk: None

    result = driver.upload_detail_images([Path("a.jpg"), Path("b.jpg")], mode="append")
    assert result["status"] == "failed"
    assert "少 2 张" in result["detail"]


def test_real_driver_reopens_the_picker_when_the_upload_never_starts():
    """队列建起来了但一直不传 → 关掉弹层重开一次再来。

    实测（2026-09-14）：执行器自己新开的标签页上，3 个文件进了队列却始终是
    「准备上传」、选中计数永远 0；同一张页面在已有标签页上 3 秒就传完第一张。

    **重试前必须先关掉弹层**：在旧弹层上再推一次文件，平台会把同一张图排两遍，
    结果是"插了 6 张而你要的是 3 张"，而照片多出来这种事事后没人看得出来。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver, DetailUploadStuck

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = StubPageSession()
    _fast_settle(driver)
    driver.detail_settle_timeout = 0.05
    screens = {"count": 0}

    def state():
        return {"image_count": screens["count"]}

    driver.detail_image_state = state
    attempts: list[int] = []
    closed: list[int] = []

    def chunk(session, paths):
        attempts.append(len(paths))
        if len(attempts) == 1:
            raise DetailUploadStuck("上传没有启动")
        # 第二次成功了，页面才有图
        screens["count"] = 3

    driver._insert_detail_chunk = chunk
    driver._close_detail_picker = lambda session: closed.append(1)

    result = driver.upload_detail_images(
        [Path("a.jpg"), Path("b.jpg"), Path("c.jpg")], mode="append")

    assert result["status"] == "passed"
    assert len(attempts) == 2   # 第一次卡住、关掉弹层、第二次成功
    assert closed


def test_real_driver_gives_up_after_one_reopen():
    """重开一次还不行就报失败，不要无限重试。"""
    from app.services.listing_browser.drivers import CdpBrowserDriver, DetailUploadStuck

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = StubPageSession()
    _fast_settle(driver)
    driver.detail_image_state = lambda: {"image_count": 0}
    driver._insert_detail_chunk = lambda session, paths: (_ for _ in ()).throw(
        DetailUploadStuck("上传没有启动"))
    driver._close_detail_picker = lambda session: True

    with pytest.raises(BrowserDriverError) as error:
        driver.upload_detail_images([Path("a.jpg")], mode="append")
    assert "没有启动" in str(error.value)


def test_dialog_takeover_answers_beforeunload():
    """`Page.enable` 一开，浏览器就把 beforeunload 交给 CDP、**不再显示给用户**；
    没人回话，渲染器主线程就永久阻塞（evaluate / navigate 全部超时）。

    这不是理论风险：三个草稿标签页就是这么被搞死的，而且事后回话也没用
    （会话一断，那个对话框就成了孤儿）。所以必须在重载**之前**装好自动回话。
    """
    from app.services.listing_browser import cdp

    session = cdp.CdpSession.__new__(cdp.CdpSession)  # 不连真浏览器
    session.timeout = 5.0
    sent: list[str] = []
    session.send = lambda method, params=None, timeout=None: sent.append(method) or {}

    answered: list[bool] = []
    done = threading.Event()

    def answer(accept: bool = True) -> None:
        answered.append(accept)
        done.set()

    session._answer_dialog = answer
    session.auto_accept_dialogs()

    assert sent == ["Page.enable"]

    # 模拟浏览器推过来的事件：应当自动回一句"确认"
    session._event_sink({"method": "Page.javascriptDialogOpening"})
    assert done.wait(timeout=2.0)
    assert answered == [True]

    # 无关事件不该触发回话
    answered.clear()
    session._event_sink({"method": "Page.loadEventFired"})
    time.sleep(0.1)
    assert answered == []


def test_reload_takes_over_dialogs_before_reloading():
    """顺序很重要：先接管对话框，再重载。

    反过来就是"重载一个带未保存改动的草稿页 → 对话框被 CDP 接管 → 没人回话 → 卡死"。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver

    session = StubPageSession()
    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = session
    driver.facts = lambda: {"draft_id": "draft-1"}

    driver.reload()

    assert session.sent[0] == "auto_accept_dialogs"
    assert "Page.reload" in session.sent
    assert session.sent.index("auto_accept_dialogs") < session.sent.index("Page.reload")


def test_real_driver_refuses_the_main_image_picker():
    """详情页和主图共用同一个 picman，只有 sceneType 不同。
    抓错帧的代价是把详情长图插进主图槽位，所以只认带 sceneType=hexwork 的帧。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver

    class Session:
        def wait_for_frame(self, needle, timeout=25.0, interval=0.25):
            # 只有主图那个弹层在，没有 hexwork 的。
            return "MAIN-FRAME" if "picman" in needle and "hexwork" not in needle else None

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = object()
    driver._click_when_present = lambda *args, **kwargs: None

    with pytest.raises(BrowserDriverError) as error:
        driver._insert_detail_chunk(Session(), [Path("a.jpg")])
    assert "主图" in str(error.value)



def test_risk_classification_only_fires_on_specific_signals():
    """风控判定只认**具体**信号。

    最要防的是误报：我们自己的图片弹层就是全屏、高 z-index 的浮层，
    如果拿"有浮层"当判据，传主图那一步会**每次运行都稳定报风控**——
    而"永远在报警的证据等于没有证据"，真人几次之后就会开始无视整个机制。
    所以浮层只当证据、不当判据。
    """
    from app.services.listing_browser.drivers import classify_risk

    publish = "https://offer-new.1688.com/industry/publish.htm?draftId=abc"

    assert classify_risk({}) is None
    assert classify_risk({"href": publish, "markers": [], "hints": []}) is None
    # 浮层不是判据 —— 这一条就是防止误伤图片弹层
    assert classify_risk({"href": publish, "overlay": {"z": 2000, "cls": "ui-dialog"}}) is None

    kind, _ = classify_risk({"href": publish, "markers": ["#nc_1_wrapper"]})
    assert kind == "风控/验证码"
    kind, _ = classify_risk({"href": publish, "hints": ["滑动验证"]})
    assert kind == "风控/验证码"
    kind, _ = classify_risk({"href": "https://sec.1688.com/punish.htm"})
    assert kind == "风控/验证码"
    # 登录态失效单独一类：要和"要人过验证"区分开，人的动作不一样
    kind, detail = classify_risk({"href": "https://login.taobao.com/member/login.jhtml"})
    assert kind == "登录态失效" and "重新登录" in detail


def test_the_risk_error_is_not_a_browser_error():
    """**整个设计的支点**：风控异常不能被那些重试循环接住。

    驱动里有二十多处等待/重试，它们捕获的是 `BrowserDriverError`
    （`DetailUploadStuck`、`FormFieldMissing` 都继承它 —— 那是它们该有的行为）。
    风控一旦继承它，就会被"点不动就再点一次"那句话吞掉，然后**反复冲击风控**。
    所以这条用继承关系钉死：谁哪天顺手把它改成继承 BrowserDriverError，
    这里立刻红。
    """
    from app.services.listing_browser.drivers import (
        BrowserDriverError,
        RiskControlDetected,
    )

    assert issubclass(RiskControlDetected, RuntimeError)
    assert not issubclass(RiskControlDetected, BrowserDriverError)
    # 但必须是 Exception —— 服务层的最后一道兜底要能接住它并写进回执
    assert issubclass(RiskControlDetected, Exception)


def test_wait_until_raises_instead_of_reporting_a_missing_element():
    """等待条自己看着风控：命中就抛，而不是等到超时报"元素没出现"。

    两者在页面上长得一模一样，但后果相反：报成"元素没出现"会被当成选择器失效，
    接着多半要重试一次；而重试正是风控最不希望我们做的事。
    """
    from app.services.listing_browser.drivers import CdpBrowserDriver, RiskControlDetected

    class RiskPage(StubPageSession):
        def evaluate(self, expression, timeout=None):
            # RISK_PROBE 里带着风控容器的列表，靠这个把"看门狗那次求值"认出来。
            if "nc_1_wrapper" in expression:
                return {"href": "https://sec.1688.com/punish.htm", "markers": [],
                        "hints": [], "title": ""}
            return False

    driver = CdpBrowserDriver(9222, "draft-1")
    driver.session = RiskPage()

    with pytest.raises(RiskControlDetected) as error:
        driver.wait_until("false", timeout=5, interval=0.1)
    assert error.value.kind == "风控/验证码"
    # 读数是留给"第一次真遇到"的证据，必须带上
    assert error.value.state.get("href", "").startswith("https://sec.1688.com")


def test_risk_control_stops_the_run_and_asks_for_a_human(tmp_path, patched_build):
    """风控拦下之后：立即中止、不重试、状态 NEEDS_HUMAN、现场与接管路径都在。

    对应交付报告 §3.1 与验收项 A10。每条断言各救一件具体的事：
      * 后续步骤一次都不能跑 —— 否则每个步骤都会再撞一次风控；
      * 状态**不能**是 FAILED —— FAILED 是"再试一次"的语义，而重跑会让风控更紧；
      * 回执里必须有接管路径 —— 只说"被拦了"不够，人要知道从哪儿进去。
    """
    from app.services.listing_browser.drivers import RiskControlDetected

    service = ListingBrowserService(Settings(tmp_path))
    driver = patched_build(FakeDriver("draft-1"))
    state = {"href": "https://sec.1688.com/punish.htm", "markers": ["#nc_1_wrapper"],
             "hints": ["滑动验证"], "title": "安全验证"}

    def blocked_by_risk(title):
        driver.calls.append("write_title")
        raise RiskControlDetected("风控/验证码", "页面出现风控拦截（命中：滑动验证）", state)

    driver.write_title = blocked_by_risk

    # 必须给标题：不给的话 `_step_title` 会直接记 skipped、根本不调 write_title，
    # 这个用例就变成"什么都没发生然后失败"，看着像风控逻辑坏了（实测踩过）。
    # `draft_id` 也要显式给：不给会退回本地演示资料包，草稿号跟假驱动对不上，
    # 于是第一步 attach 就因"草稿不一致"失败 —— 那测到的就不是风控了。
    receipt, _ = service.create_run("pilot", BrowserRunInput(
        **draft_payload(draft_id="draft-1", title="风控测试标题")))
    done = wait_for_finish(service, receipt["run_id"])

    steps = {step["name"]: step for step in done["steps"]}
    assert "write_title" in driver.calls, "触发点没被调用，这个用例什么都没测到"
    assert done["status"] == "NEEDS_HUMAN"
    assert "请不要重跑" in done["message"]
    assert steps["title"]["status"] == "blocked"

    # 后面的步骤一次都没跑 —— 这是"不重试、不连撞"的实际含义
    for name in ("main_image", "detail_image", "category_attributes",
                 "single_sku", "dimensions", "compare", "save_draft"):
        assert steps[name]["status"] == "blocked", name
        assert "平台拦下" in (steps[name]["detail"] or "")
    assert "save_draft" not in driver.calls
    assert "write_dimensions" not in driver.calls
    assert "write_sku" not in driver.calls

    # 现场与接管路径
    risk = done["risk_control"]
    assert risk["kind"] == "风控/验证码"
    assert risk["url"] == state["href"]
    assert risk["matched_markers"] == ["#nc_1_wrapper"]
    assert "VNC" in risk["handover"] and "5900" in risk["handover"]
    assert "不会自动重跑" in risk["handover"]
    assert "99-风控拦截.png" in (done.get("evidence") or [])

    # 人工清单第一条必须是"接管浏览器" —— 排在最后等于没写
    first = done["manual_checklist"][0]
    assert first["key"] == "risk_control_handover"
    assert first["state"] == "executor_blocked"
    assert first["required_before_publish"] is True


def test_the_executor_never_closes_the_tab_it_worked_in():
    """现场是留给人的：执行器不许关标签页。

    风控中止后要人工接管，靠的全是"那个标签页还在"。这件事在功能测试里
    **完全看不出来**（页被关掉照样能通过测试），所以用源码级断言钉住：
    谁哪天觉得"结束前顺手清理一下"，就会把人接管的现场一起清掉。

    `driver.close()` 关的是 CDP 连接（WebSocket），不是标签页 —— 这两件事
    很容易被当成一件事，所以在服务层那里也写了注释。
    """
    source = (Path(__file__).resolve().parents[1]
              / "app/services/listing_browser/drivers.py").read_text(encoding="utf-8")
    assert "closeTarget" not in source
