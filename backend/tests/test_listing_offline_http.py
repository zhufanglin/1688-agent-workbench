from __future__ import annotations

import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

import pytest
from fastapi.testclient import TestClient
from PIL import Image


def png_bytes(color: str = "red", size: tuple[int, int] = (800, 800)) -> bytes:
    """默认造一张平台合规的图：1:1 且边长 ≥800px。

    以前这里是 16×16——在资料里塞一张平台会拦下的图，测试却是绿的，等于把
    "能不能真的写进平台"这件事漏掉了。夹具应当代表可用的资料。
    """
    output = io.BytesIO()
    Image.new("RGB", size, color).save(output, format="PNG")
    return output.getvalue()


def build_app(tmp_path: Path, *, session_required: bool = False):
    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="test-access-token",
        safety_hash_secret="test-safety-secret",
        session_required=session_required,
    )

    def forbidden_model_factory(_session):
        raise AssertionError("listing-offline HTTP must not access a model")

    return create_app(settings, model_gateway_factory=forbidden_model_factory)


def add_user(app, user_id: str) -> None:
    from app.domain.models import User

    with app.state.session_factory() as session:
        session.add(User(id=user_id, display_name=user_id.title()))
        session.commit()


def select_user(client: TestClient, app, user_id: str) -> None:
    from app.services.session_service import COOKIE_NAME, create_session_cookie

    client.cookies.set(COOKIE_NAME, create_session_cookie(app.state.settings, user_id))


def upload_png(client: TestClient, *, color: str = "red") -> tuple[str, bytes]:
    content = png_bytes(color)
    response = client.post(
        "/api/files",
        files={"file": (f"{color}.png", content, "image/png")},
    )
    assert response.status_code == 201
    return response.json()["id"], content


def create_bundle(client: TestClient, file_ids: list[str]):
    return client.post("/api/listing-offline/bundles", json={"file_ids": file_ids})


def product_for(media: list[dict], *, title: str = "测试杯子") -> dict:
    first = media[0]
    return {
        "schema_version": "listing.local.v1",
        "platform": "1688",
        "test_data": True,
        "product_id": "cup-001",
        "store_name": "测试店铺",
        "category": "杯具",
        "title": title,
        "description": "仅用于离线验证",
        "attributes": {"材质": "陶瓷"},
        "minimum_order": 1,
        "logistics": {
            "shipping_template": "测试模板",
            "dispatch_from": "浙江",
            "lead_time": "3天",
        },
        "media": [
            {
                "id": "main-image",
                "path": first["path"],
                "role": "main",
                "sha256": first["sha256"],
            }
        ],
        "skus": [
            {
                "id": "sku-001",
                "specs": {"颜色": "白色"},
                "price": "19.90",
                "stock": 10,
                "image_id": "main-image",
            }
        ],
    }


def test_listing_offline_routes_require_session_and_strict_bundle_shape(tmp_path: Path) -> None:
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        anonymous = create_bundle(client, ["file-id"])
        select_user(client, app, "pilot")
        empty = create_bundle(client, [])
        duplicate = create_bundle(client, ["same", "same"])
        too_many = create_bundle(client, [f"file-{index}" for index in range(41)])
        wrong_type = client.post(
            "/api/listing-offline/bundles", json={"file_ids": [123]}
        )

    assert anonymous.status_code == 401
    assert anonymous.json()["error"]["code"] == "session_required"
    for response in (empty, duplicate, too_many, wrong_type):
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


def test_bundle_is_controlled_idempotent_and_owner_isolated(tmp_path: Path) -> None:
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        add_user(app, "other")
        select_user(client, app, "pilot")
        pilot_file, _ = upload_png(client)
        second_file, _ = upload_png(client, color="blue")
        created = create_bundle(client, [pilot_file, second_file])
        reused = create_bundle(client, [second_file, pilot_file])

        assert created.status_code == 201
        assert reused.status_code == 200
        assert reused.json() == created.json()
        assert len(created.json()["media"]) == 2
        media = created.json()["media"][0]
        path = PurePosixPath(media["path"])
        assert not path.is_absolute()
        assert ".." not in path.parts
        assert ":" not in media["path"]
        assert "red.png" not in media["path"]
        assert media["file_id"] == pilot_file

        select_user(client, app, "other")
        foreign = create_bundle(client, [pilot_file])
        foreign_bundle_validate = client.post(
            "/api/listing-offline/validate",
            json={
                "product": product_for(created.json()["media"]),
                "material_bundle_id": created.json()["id"],
            },
        )
        foreign_bundle_task = client.post(
            "/api/listing-offline/tasks",
            json={
                "product": product_for(created.json()["media"]),
                "material_bundle_id": created.json()["id"],
            },
        )
        other_file, _ = upload_png(client)
        other_created = create_bundle(client, [other_file])

    assert foreign.status_code == 404
    assert foreign.json()["error"]["code"] == "file_not_found"
    assert foreign_bundle_validate.status_code == 404
    assert foreign_bundle_task.status_code == 404
    assert other_created.status_code == 201
    assert other_created.json()["id"] != created.json()["id"]


def test_bundle_rejects_unavailable_or_invalid_image_without_path_leak(tmp_path: Path) -> None:
    from app.domain.models import StoredFile
    from app.services.file_store import FileStore

    app = build_app(tmp_path)
    with TestClient(app) as client:
        file_id, _ = upload_png(client)
        with app.state.session_factory() as session:
            stored = session.get(StoredFile, file_id)
            real_path = FileStore(app.state.settings, session).resolve(stored)
            real_path.unlink()
        unavailable = create_bundle(client, [file_id])

        malformed = client.post(
            "/api/files",
            files={
                "file": (
                    "broken.png",
                    b"\x89PNG\r\n\x1a\nnot-a-real-image",
                    "image/png",
                )
            },
        )
        malformed_bundle = create_bundle(client, [malformed.json()["id"]])

    assert unavailable.status_code == 404
    assert malformed_bundle.status_code == 422
    assert str(tmp_path) not in unavailable.text
    assert str(tmp_path) not in malformed_bundle.text


def test_validate_returns_business_issues_and_never_leaks_submitted_paths(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    with TestClient(app) as client:
        file_id, _ = upload_png(client)
        bundle = create_bundle(client, [file_id]).json()
        product = product_for(bundle["media"])
        valid = client.post(
            "/api/listing-offline/validate",
            json={"product": product, "material_bundle_id": bundle["id"]},
        )

        bad_sha = product_for(bundle["media"])
        bad_sha["media"][0]["sha256"] = "0" * 64
        invalid_sha = client.post(
            "/api/listing-offline/validate",
            json={"product": bad_sha, "material_bundle_id": bundle["id"]},
        )

        secret_path = "C:/Users/example/secret/product.png"
        bad_path = product_for(bundle["media"])
        bad_path["media"][0]["path"] = secret_path
        invalid_path = client.post(
            "/api/listing-offline/validate",
            json={"product": bad_path, "material_bundle_id": bundle["id"]},
        )
        bad_shape = client.post(
            "/api/listing-offline/validate",
            json={"product": [], "material_bundle_id": bundle["id"]},
        )

    assert valid.status_code == 200
    assert valid.json() == {"valid": True, "issues": []}
    assert invalid_sha.status_code == 200
    assert invalid_sha.json()["valid"] is False
    assert invalid_sha.json()["issues"]
    assert invalid_path.status_code == 200
    assert invalid_path.json()["valid"] is False
    assert secret_path not in invalid_path.text
    assert bad_shape.status_code == 422


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("attributes", []),
        ("attributes", {"材质": []}),
        ("logistics", []),
        ("media", {}),
        ("media", [[]]),
        ("media", [{"id": [], "path": {}, "role": 1, "sha256": []}]),
        ("skus", {}),
        ("skus", [[]]),
        (
            "skus",
            [{"id": [], "specs": [], "price": {}, "stock": False, "image_id": []}],
        ),
    ],
)
def test_validate_treats_nested_type_errors_as_business_issues(
    tmp_path: Path, field: str, bad_value
) -> None:
    app = build_app(tmp_path)
    with TestClient(app) as client:
        file_id, _ = upload_png(client)
        bundle = create_bundle(client, [file_id]).json()
        product = product_for(bundle["media"])
        product[field] = bad_value
        response = client.post(
            "/api/listing-offline/validate",
            json={"product": product, "material_bundle_id": bundle["id"]},
        )

    assert response.status_code == 200
    assert response.json()["valid"] is False
    assert response.json()["issues"]
    assert str(tmp_path) not in response.text


def test_tasks_are_idempotent_listed_owner_gated_and_preview_is_hardened(tmp_path: Path) -> None:
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        add_user(app, "other")
        select_user(client, app, "pilot")
        file_id, _ = upload_png(client)
        bundle = create_bundle(client, [file_id]).json()
        product = product_for(bundle["media"], title="<script>alert(1)</script>")
        payload = {"product": product, "material_bundle_id": bundle["id"]}
        created = client.post("/api/listing-offline/tasks", json=payload)
        reused = client.post("/api/listing-offline/tasks", json=payload)
        task = created.json()
        listed = client.get("/api/listing-offline/tasks")
        detail = client.get(f"/api/listing-offline/tasks/{task['task_id']}")
        preview = client.get(task["preview_url"])

        select_user(client, app, "other")
        foreign_detail = client.get(f"/api/listing-offline/tasks/{task['task_id']}")
        foreign_preview = client.get(
            f"/api/listing-offline/tasks/{task['task_id']}/preview"
        )
        foreign_revalidate = client.post(
            f"/api/listing-offline/tasks/{task['task_id']}/revalidate", json={}
        )

    assert created.status_code == 201
    assert reused.status_code == 200
    assert reused.json()["task_id"] == task["task_id"]
    assert task["mode"] == "offline_only"
    assert task["status"] == "OFFLINE_READY"
    assert task["validation"]["status"] == "VALID"
    assert task["validation"]["issues"] == []
    assert task["preview_url"].endswith(f"/{task['task_id']}/preview")
    assert task["store_connected"] is False
    assert task["browser_executed"] is False
    assert task["published"] is False
    assert len(task["snapshot_hash"]) == 64
    assert listed.status_code == 200
    assert [row["task_id"] for row in listed.json()] == [task["task_id"]]
    assert detail.json()["product"] == product
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("text/html")
    policy = preview.headers["content-security-policy"]
    for directive in (
        "default-src 'none'",
        "script-src 'none'",
        "base-uri 'none'",
        "connect-src 'none'",
        "frame-ancestors 'none'",
        "sandbox",
    ):
        assert directive in policy
    assert "<script>" not in preview.text
    assert "&lt;script&gt;" in preview.text
    assert str(tmp_path) not in preview.text
    assert foreign_detail.status_code == 404
    assert foreign_preview.status_code == 404
    assert foreign_revalidate.status_code == 404


def test_invalid_product_creates_blocked_task_without_preview(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    with TestClient(app) as client:
        file_id, _ = upload_png(client)
        bundle = create_bundle(client, [file_id]).json()
        product = product_for(bundle["media"])
        product["skus"][0]["price"] = 19.9
        created = client.post(
            "/api/listing-offline/tasks",
            json={"product": product, "material_bundle_id": bundle["id"]},
        )

    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "BLOCKED"
    assert body["validation"]["status"] == "INVALID"
    assert body["validation"]["issues"]
    assert body["preview_url"] is None


def test_source_deletion_invalidates_ready_preview_but_preserves_terminal_status(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    with TestClient(app) as client:
        file_id, _ = upload_png(client)
        bundle = create_bundle(client, [file_id]).json()
        product = product_for(bundle["media"])
        created = client.post(
            "/api/listing-offline/tasks",
            json={"product": product, "material_bundle_id": bundle["id"]},
        ).json()
        deleted = client.delete(f"/api/files/{file_id}")
        preview = client.get(created["preview_url"])
        detail = client.get(f"/api/listing-offline/tasks/{created['task_id']}")
        revalidated = client.post(
            f"/api/listing-offline/tasks/{created['task_id']}/revalidate", json={}
        )

    assert deleted.status_code == 200
    assert preview.status_code == 409
    assert preview.json()["error"]["code"] == "preview_unavailable"
    assert detail.json()["status"] == "OFFLINE_READY"
    assert detail.json()["validation"]["status"] == "INVALID"
    assert detail.json()["preview_url"] is None
    assert revalidated.status_code == 200
    assert revalidated.json()["status"] == "OFFLINE_READY"
    assert revalidated.json()["validation"]["status"] == "INVALID"


def test_source_tamper_invalidates_preview_and_reports_no_os_path(tmp_path: Path) -> None:
    from app.domain.models import StoredFile
    from app.services.file_store import FileStore

    app = build_app(tmp_path)
    with TestClient(app) as client:
        file_id, original = upload_png(client)
        bundle = create_bundle(client, [file_id]).json()
        product = product_for(bundle["media"])
        task = client.post(
            "/api/listing-offline/tasks",
            json={"product": product, "material_bundle_id": bundle["id"]},
        ).json()
        with app.state.session_factory() as session:
            stored = session.get(StoredFile, file_id)
            source_path = FileStore(app.state.settings, session).resolve(stored)
            source_path.write_bytes(png_bytes("blue"))
        preview = client.get(task["preview_url"])
        revalidated = client.post(
            f"/api/listing-offline/tasks/{task['task_id']}/revalidate", json={}
        )

    assert hashlib.sha256(original).hexdigest() == bundle["media"][0]["sha256"]
    assert preview.status_code == 409
    assert revalidated.json()["validation"]["status"] == "INVALID"
    assert revalidated.json()["validation"]["issues"]
    assert str(source_path) not in revalidated.text


def test_bundle_and_task_survive_app_recreation(tmp_path: Path) -> None:
    first_app = build_app(tmp_path)
    with TestClient(first_app) as client:
        file_id, _ = upload_png(client)
        bundle = create_bundle(client, [file_id]).json()
        product = product_for(bundle["media"])
        created = client.post(
            "/api/listing-offline/tasks",
            json={"product": product, "material_bundle_id": bundle["id"]},
        ).json()

    recreated_app = build_app(tmp_path)
    with TestClient(recreated_app) as client:
        listed = client.get("/api/listing-offline/tasks")
        preview = client.get(created["preview_url"])
        reused_bundle = create_bundle(client, [file_id])

    assert listed.status_code == 200
    assert [item["task_id"] for item in listed.json()] == [created["task_id"]]
    assert preview.status_code == 200
    assert reused_bundle.status_code == 200
    assert reused_bundle.json()["id"] == bundle["id"]


def test_concurrent_repeats_converge_on_one_bundle_and_one_task(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    with TestClient(app) as client:
        file_id, _ = upload_png(client)

        def prepare_bundle():
            with app.state.session_factory() as session:
                return app.state.listing_offline_store.create_bundle(
                    session, "pilot", [file_id]
                )

        with ThreadPoolExecutor(max_workers=4) as executor:
            bundle_results = list(executor.map(lambda _: prepare_bundle(), range(4)))

        bundle_ids = {bundle["id"] for bundle, _created in bundle_results}
        assert len(bundle_ids) == 1
        assert sum(created for _bundle, created in bundle_results) == 1
        bundle = app.state.listing_offline_store.project_bundle(bundle_results[0][0])
        product = product_for(bundle["media"])

        def prepare_task():
            with app.state.session_factory() as session:
                return app.state.listing_offline_store.create_task(
                    session, "pilot", bundle["id"], product
                )

        with ThreadPoolExecutor(max_workers=4) as executor:
            task_results = list(executor.map(lambda _: prepare_task(), range(4)))

    task_ids = {task["id"] for task, _created in task_results}
    assert len(task_ids) == 1
    assert sum(created for _task, created in task_results) == 1


# ------------------------------------------------- 用户上传照片 → 真实资料任务


def upload_image(client: TestClient, name: str, color: str,
                 size: tuple[int, int] = (800, 800)) -> str:
    response = client.post(
        "/api/files", files={"file": (name, png_bytes(color, size), "image/png")})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload_product(**overrides) -> dict:
    product = {
        "schema_version": "listing.local.v1",
        "platform": "1688",
        "test_data": True,
        "product_id": "UPLOAD-001",
        "store_name": "上传测试店铺",
        "category": "玩具/公仔玩偶",
        "title": "上传照片建立的商品",
        "description": "由用户上传照片建立的真实资料任务。",
        "attributes": {"款式": "单款"},
        "minimum_order": 1,
        "logistics": {
            "shipping_template": "按件计费模板",
            "dispatch_from": "广东深圳",
            "lead_time": "48小时发货",
        },
        "skus": [{"id": "SKU-1", "specs": {"款式": "单款"}, "price": "29.90", "stock": 8}],
    }
    product.update(overrides)
    return product


def test_uploads_become_a_valid_task_with_the_server_owning_media_paths(tmp_path: Path) -> None:
    """用户上传照片就能建任务——调用方不该、也做不到自己算 media 的 path 与 sha256。

    资料包会重命名素材，所以 media 必须由服务端读回上传结果来组装；
    其余资料字段仍走同一套校验，服务端不替用户编造事实。
    """
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        main_id = upload_image(client, "main.png", "red")
        side_id = upload_image(client, "side.png", "blue")

        created = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": [main_id, side_id],
            "main_index": 1,
            "product": upload_product(),
            "platform_binding": {
                "draft_id": "6aa66093e4b0b49e2e8873c4",
                "category_id": "122962005",
                "category_name": "玩具公仔、玩偶、娃娃玩偶",
                "field_map": {"color_spec": "青绿色"},
            },
        })
        assert created.status_code == 201, created.text
        task = created.json()
        assert task["validation"]["status"] == "VALID", task["validation"]["issues"]
        assert task["status"] == "OFFLINE_READY"
        assert task["preview_url"]

        media = task["product"]["media"]
        assert [item["id"] for item in media] == ["upload-1", "upload-2"]
        assert media[0]["role"] == "main"
        assert media[1]["role"] == "sku"
        # path 必须指向资料包内重命名后的真实相对路径
        assert all(item["path"].startswith("assets/") for item in media)
        assert all(len(item["sha256"]) == 64 for item in media)
        # 单 SKU 且未指定 image_id 时自动挂到第一张图，否则校验会报"未对应资料包图片"
        assert task["product"]["skus"][0]["image_id"] == "upload-1"

        assert task["platform_binding"]["field_map_keys"] == ["color_spec"]
        assert task["platform_binding"]["carries_publish_authority"] is False
        assert task["browser_executed"] is False
        assert task["browser"]["run_count"] == 0


def test_uploads_reject_missing_file_and_report_incomplete_material(tmp_path: Path) -> None:
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        file_id = upload_image(client, "only.png", "red")

        missing = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": ["does-not-exist"], "product": upload_product()})
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "file_not_found"

        # 资料缺字段：任务应当被判 INVALID，而不是假装成功
        response = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": [file_id],
            "product": upload_product(store_name="", attributes={})})
        assert response.status_code == 201, response.text
        task = response.json()
        assert task["validation"]["status"] == "INVALID"
        assert task["status"] == "BLOCKED"
        assert task["preview_url"] is None
        assert any("store_name" in issue for issue in task["validation"]["issues"])

        bad_index = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": [file_id], "main_index": 5, "product": upload_product()})
        assert bad_index.status_code == 422
        assert bad_index.json()["error"]["code"] == "main_index_invalid"


def test_a_whole_set_of_photos_can_be_main_images(tmp_path: Path) -> None:
    """一组彩盒素材就是一个商品 5 张主图，5 张都得进得去。

    原来只收一个 `main_index`，其余照片被标成 `role: sku`，而执行器只认
    `main` / `detail` —— "传 5 张只写 1 张"是**静默**发生的。这条锁住新形态，
    也锁住"超限必须报错而不是静默截断"。
    """
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        file_ids = [upload_image(client, f"shot{n}.png", color)
                    for n, color in enumerate(("red", "green", "blue", "yellow", "purple"), 1)]

        created = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": file_ids,
            "main_indices": [1, 2, 3, 4, 5],
            "product": upload_product(),
            "platform_binding": {"draft_id": "draft-1", "category_name": "包装 > 纸类包装容器 > 纸盒"},
        })
        assert created.status_code == 201, created.text
        task = created.json()
        assert task["validation"]["status"] == "VALID", task["validation"]["issues"]

        media = task["product"]["media"]
        assert [item["role"] for item in media] == ["main"] * 5, (
            "5 张主图必须全部标成 main —— 剩下的标 sku 就等于静默丢掉")
        # SKU 图跟着**第一张主图**走，不是"上传列表里的第一张"。
        assert task["product"]["skus"][0]["image_id"] == "upload-1"

        # 计划里必须能看到这一组主图，而且没有"没被写进去"的照片。
        plan = client.post("/api/listing-browser/plan", json={
            "request_id": "plan-many-mains", "task_id": task["task_id"]})
        assert plan.status_code == 200, plan.text
        body = plan.json()
        assert len(body["main_images"]) == 5
        assert body["media_not_written"] == []
        assert body["category_name"] == "包装 > 纸类包装容器 > 纸盒"


def test_the_upload_marks_only_the_chosen_ones_and_reports_the_rest(tmp_path: Path) -> None:
    """只标了 1 张时：那一张进主图，另一张被**明确报出来**，不是静默消失。"""
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        first = upload_image(client, "main.png", "red")
        second = upload_image(client, "extra.png", "blue")

        # 老写法（只给 main_index）必须继续能用：这是既有调用方的契约。
        legacy = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": [first, second], "main_index": 2,
            "product": upload_product()})
        assert legacy.status_code == 201, legacy.text
        legacy_task = legacy.json()
        assert [item["role"] for item in legacy_task["product"]["media"]] == ["sku", "main"]
        assert legacy_task["product"]["skus"][0]["image_id"] == "upload-2", (
            "SKU 图要跟着人选的那张主图，不是上传列表里的第一张")

        plan = client.post("/api/listing-browser/plan", json={
            "request_id": "plan-one-main", "task_id": legacy_task["task_id"]})
        assert plan.status_code == 200, plan.text
        body = plan.json()
        assert len(body["main_images"]) == 1
        assert len(body["media_not_written"]) == 1, (
            "没用上的照片必须露在计划里，否则用户永远不知道它被丢了")


def test_upload_refuses_unusable_main_sets(tmp_path: Path) -> None:
    """主图下标组必须是"能用的"：重复、空、0 起、超过 5 张都要在入口拒掉。

    写成一次跑完多个用例（而不是 parametrize）：本机的批量删除护栏会在
    重复清理临时目录时报 SystemExit，把 parametrize 的每个分支都变成假失败。
    """
    cases = [
        ({"main_indices": [1, 1]}, "重复序号"),
        ({"main_indices": []}, "空列表"),
        ({"main_indices": [0]}, "0 起不对（平台是 1 起）"),
        ({"main_indices": [1, 2, 3, 4, 5, 6]}, "超过 5 个主图位"),
    ]
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        file_ids = [upload_image(client, f"n{n}.png", "red") for n in range(1, 7)]
        for payload, reason in cases:
            response = client.post("/api/listing-offline/tasks/from-uploads", json={
                "file_ids": file_ids, "product": upload_product(), **payload})
            assert response.status_code == 422, f"{reason}：{response.text}"
            assert response.json()["error"]["code"] == "validation_error", (
                f"{reason}：{response.json()}")


def test_the_new_draft_id_is_written_back_and_the_task_still_dedupes(tmp_path: Path) -> None:
    """新建出来的草稿号要记回资料任务，而且**不能**因此变成一条"新资料"。

    回填只改 `snapshot`，不改 `snapshot_hash`：哈希是"同一批资料"的去重键，
    跟着草稿号一起变的话，同一份资料再提交一次就会多出一条重复任务 ——
    而草稿号是这条任务后来长出来的属性，不是资料的固有内容。
    """
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        file_id = upload_image(client, "shot.png", "red")
        created = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": [file_id], "main_indices": [1], "product": upload_product()})
        assert created.status_code == 201, created.text
        task = created.json()
        assert task["platform_binding"]["draft_id"] is None, "上传建任务时还没有草稿号"
        original_hash = task["snapshot_hash"]

        store = app.state.listing_offline_store
        with app.state.session_factory() as session:
            bound = store.bind_draft(session, "pilot", task["task_id"], "6aa8d4dde4b06eafd7755245")
        assert bound is not None

        refreshed = client.get(f"/api/listing-offline/tasks/{task['task_id']}").json()
        assert refreshed["platform_binding"]["draft_id"] == "6aa8d4dde4b06eafd7755245"
        assert refreshed["platform_binding"]["present"] is True
        assert refreshed["snapshot_hash"] == original_hash, (
            "回填草稿号不能改去重键，否则同一批资料会多出一条重复任务")

        # 回填之后，计划就该对着这条草稿写，而不是再新建一条。
        plan = client.post("/api/listing-browser/plan", json={
            "request_id": "plan-after-bind", "task_id": task["task_id"]})
        assert plan.status_code == 200, plan.text
        body = plan.json()
        assert body["draft_id"] == "6aa8d4dde4b06eafd7755245"
        assert body["create_draft"] is False
        assert body["blocked_reasons"] == []

        # 同一批照片再提交一次：命中的还是这一条任务（草稿号一起带出来）。
        again = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": [file_id], "main_indices": [1], "product": upload_product()})
        assert again.status_code == 200, again.text
        assert again.json()["task_id"] == task["task_id"], "同一批资料不该多出一条任务"


def test_write_back_refuses_a_draft_id_that_is_not_a_platform_id(tmp_path: Path) -> None:
    """草稿号是平台给的；回填入口也得挡住乱七八糟的东西（例如整条网址）。"""
    from app.services.listing_offline.http_bridge import ListingBridgeError

    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        file_id = upload_image(client, "shot.png", "red")
        task = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": [file_id], "main_indices": [1], "product": upload_product()}).json()

        store = app.state.listing_offline_store
        for bad in ("", "  ", "https://offer-new.1688.com/publish.htm?draftId=x", "abc"):
            with app.state.session_factory() as session:
                with pytest.raises(ListingBridgeError):
                    store.bind_draft(session, "pilot", task["task_id"], bad)

        # 别人的任务也绑不上：owner 必须对得上
        with app.state.session_factory() as session:
            with pytest.raises(ListingBridgeError):
                store.bind_draft(session, "someone-else", task["task_id"],
                                 "6aa8d4dde4b06eafd7755245")


def test_detail_photos_are_marked_and_reach_the_plan(tmp_path: Path) -> None:
    """上传时标成详情的照片，要真的标成 `role=detail` 并进计划。

    这条链以前是**断的**：`from-uploads` 只认主图，一组彩盒素材里的详情图（14 张）
    只能全标成 `sku` —— 既不是主图也不是详情图，执行器一张都不会上传，
    回执里只写一句"资料里没有详情图素材"（实测踩到）。"没素材"和"没标"是两回事。
    """
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        # 每张颜色不同：同色的 PNG 字节一样，会被文件去重成**同一个编号**，
        # 于是 file_ids 里有重复项直接 422（这是夹具的坑，不是被测逻辑）。
        file_ids = [upload_image(client, f"n{n}.png", color)
                    for n, color in enumerate(
                        ("red", "green", "blue", "yellow"), 1)]

        created = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": file_ids,
            "main_indices": [1],
            "detail_indices": [2, 3],
            "product": upload_product(),
            "platform_binding": {
                "draft_id": "draft-1", "category_name": "包装 > 纸类包装容器 > 纸盒"},
        })
        assert created.status_code == 201, created.text
        task = created.json()
        assert task["validation"]["status"] == "VALID", task["validation"]["issues"]
        assert [item["role"] for item in task["product"]["media"]] == [
            "main", "detail", "detail", "sku"]

        plan = client.post("/api/listing-browser/plan", json={
            "request_id": "plan-details", "task_id": task["task_id"]}).json()
        assert len(plan["detail_images"]) == 2, "标了详情的两张要进计划"
        assert plan["detail_images_dropped"] == 0
        assert plan["detail_image_mode"] == "keep"
        # 第 4 张两边都没占 → 必须露在计划里，不能静默丢
        assert len(plan["media_not_written"]) == 1


def test_a_photo_cannot_be_both_main_and_detail(tmp_path: Path) -> None:
    """一张照片只能占一边。两边都标不会"两处都传"，只会让人以为都传了。"""
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        file_ids = [upload_image(client, f"n{n}.png", color)
                    for n, color in enumerate(("red", "green", "blue"), 1)]
        cases = [
            ({"main_indices": [1, 2], "detail_indices": [2]}, "主图与详情图重叠"),
            ({"detail_indices": [1, 1]}, "详情图重复"),
            ({"detail_indices": [0]}, "详情图 0 起不对"),
            ({"detail_indices": [9]}, "详情图越界"),
            ({"detail_indices": []}, "详情图空列表"),
        ]
        for payload, reason in cases:
            response = client.post("/api/listing-offline/tasks/from-uploads", json={
                "file_ids": file_ids, "product": upload_product(), **payload})
            assert response.status_code == 422, f"{reason}：{response.text}"
            assert response.json()["error"]["code"] == "validation_error", reason

        # 只要主图不要详情图：老行为，仍然可以
        plain = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": file_ids, "main_indices": [1, 2, 3],
            "product": upload_product()})
        assert plain.status_code == 201, plain.text
        assert [item["role"] for item in plain.json()["product"]["media"]] == [
            "main", "main", "main"]


def test_uploads_refuse_publish_authority_in_binding(tmp_path: Path) -> None:
    app = build_app(tmp_path, session_required=True)
    with TestClient(app) as client:
        select_user(client, app, "pilot")
        file_id = upload_image(client, "one.png", "green")
        response = client.post("/api/listing-offline/tasks/from-uploads", json={
            "file_ids": [file_id],
            "product": upload_product(),
            "platform_binding": {"draft_id": "x", "publish_ready": True},
        })
        assert response.status_code == 201, response.text
        task = response.json()
        assert task["validation"]["status"] == "INVALID"
        assert any("发布只能由人工" in issue for issue in task["validation"]["issues"])


def test_uploads_reject_images_the_platform_would_refuse(tmp_path: Path) -> None:
    """平台会在保存时用它自己的前端校验拦下不合格的图：
    "比例1:1，尺寸800px及以上，小于5MB，格式为PNG/JPEG/JPG/BMP"。

    实测：非 1:1 或小于 800px 的主图，执行器已经把字段写了大半，到"保存草稿"才被拦下——
    用户看到的就是"进行到一半卡住"。所以这类图必须在建任务前就被拒，
    并且说清楚违反的是哪一条、当前值是多少。
    """
    app = build_app(tmp_path, session_required=True)
    body = {
        "main_index": 1,
        "product": upload_product(),
        "platform_binding": {
            "draft_id": "6aa66093e4b0b49e2e8873c4",
            "category_id": "122962005",
            "category_name": "玩具公仔、玩偶、娃娃玩偶",
        },
    }
    with TestClient(app) as client:
        select_user(client, app, "pilot")

        # 4:3 的主图：平台要求 1:1
        wide = upload_image(client, "wide.png", "red", size=(1200, 800))
        refused = client.post("/api/listing-offline/tasks/from-uploads",
                              json={**body, "file_ids": [wide]})
        assert refused.status_code == 422
        assert refused.json()["error"]["code"] == "image_unsuitable"
        message = refused.json()["error"]["message"]
        assert "1:1" in message and "1200×800" in message

        # 正方形但太小：平台要求边长 ≥800px
        small = upload_image(client, "small.png", "blue", size=(640, 640))
        refused = client.post("/api/listing-offline/tasks/from-uploads",
                              json={**body, "file_ids": [small]})
        assert refused.status_code == 422
        assert "800" in refused.json()["error"]["message"]

        # WebP 不在平台的格式白名单里，入口就拒
        output = io.BytesIO()
        Image.new("RGB", (800, 800), "green").save(output, format="WEBP")
        webp = client.post("/api/files", files={
            "file": ("shot.webp", output.getvalue(), "image/webp")})
        assert webp.status_code == 201
        refused = client.post("/api/listing-offline/tasks/from-uploads",
                              json={**body, "file_ids": [webp.json()["id"]]})
        assert refused.status_code == 422
        assert "PNG" in refused.json()["error"]["message"]

        # 附图不受 1:1 限制，只要格式与体积合规
        banner = upload_image(client, "banner.png", "black", size=(1200, 400))
        good = upload_image(client, "good.png", "white", size=(800, 800))
        created = client.post("/api/listing-offline/tasks/from-uploads",
                              json={**body, "file_ids": [good, banner]})
        assert created.status_code == 201, created.text
        assert created.json()["validation"]["status"] == "VALID"
