# Step 1 incremental review package

Base/Head: 89552c96efd1b02893426c75383b9366e6d603e9 (unchanged; user requested direct dirty checkout). No commits. This is the turn-only diff against captured pre-turn contents; do not inspect the entire dirty git diff. Includes backend loader/handler/registry/API + UI/tests. Roadmap, README, manifest and presentation report are separate human docs, not skill instruction changes.

```diff
--- a/backend/app/services/skill_registry.py
+++ b/backend/app/services/skill_registry.py
@@ -8,12 +8,13 @@
 from sqlalchemy.orm import Session
 
 from app.domain.enums import ModelMode, RiskLevel, RunStatus
 from app.domain.models import SkillRun, Task, TaskRun
 from app.domain.schemas import ModelRunRequest
 from app.repositories.tasks import TaskRepository
+from app.services.ark_skill_loader import ArkDesignProfile, ArkSkillLoader
 
 
 class UnknownSkillError(LookupError):
     pass
 
 
@@ -67,14 +68,15 @@
     default_model_mode: ModelMode
     instructions: str
     handler_type: str = "text"
 
 
 class SkillRegistry:
+    def __init__(self, *, ark_skill_loader: ArkSkillLoader | None = None) -> None:
-    def __init__(self) -> None:
         self._definitions: dict[str, SkillDefinition] = {}
+        self.ark_skill_loader = ark_skill_loader or ArkSkillLoader()
 
     def register(self, definition: SkillDefinition) -> None:
         if definition.name in self._definitions:
             raise ValueError(f"duplicate skill: {definition.name}")
         self._definitions[definition.name] = definition
 
@@ -101,14 +103,14 @@
     "store_diagnosis",
     "product_asset_plan",
     "product_image_generate",
 )
 
 
+def create_default_registry(*, project_root=None) -> SkillRegistry:
+    registry = SkillRegistry(ark_skill_loader=ArkSkillLoader(project_root))
-def create_default_registry() -> SkillRegistry:
-    registry = SkillRegistry()
     for module_name in SKILL_MODULES:
         module = import_module(f"app.skills.{module_name}")
         registry.register(
             SkillDefinition(
                 name=module.NAME,
                 title=module.TITLE,
@@ -203,12 +205,15 @@
         )
         if metadata is not None and metadata.skill_version != definition.version:
             raise ValueError(
                 f"Agent metadata version {metadata.skill_version} does not match "
                 f"{definition.name} version {definition.version}"
             )
+        # Load project-owned planning resources before creating a SkillRun. A
+        # missing/corrupt profile must not leave a misleading RUNNING row.
+        visual_profiles = self._visual_profiles(skill_name)
         # Preserve the caller's validated business payload for exact Agent-step
         # evidence matching; defaults added for the model are not fabricated input.
         persisted_input = validated_input.model_dump(mode="json", exclude_unset=True)
         if metadata is not None:
             persisted_input[AGENT_EXECUTION_METADATA_KEY] = metadata.model_dump(mode="json")
         task_repository = TaskRepository(self.session)
@@ -225,24 +230,29 @@
         )
         self.session.add(skill_run)
         self.session.flush()
 
         model_mode = context.model_mode or definition.default_model_mode
         schema_json = json.dumps(definition.output_model.model_json_schema(), ensure_ascii=False)
+        system_instructions = definition.instructions
+        if visual_profiles:
+            system_instructions = self._asset_planning_instructions(
+                definition.instructions, visual_profiles
+            )
         try:
             response = self.model_gateway.run(
                 ModelRunRequest(
                     conversation_id=context.conversation_id or task.id,
                     task_run_id=task_run.id,
                     skill_run_id=skill_run.id,
                     model_mode=model_mode,
                     reasoning_effort=context.reasoning_effort,
                     input_items=[
                         {
                             "role": "system",
+                            "content": f"{system_instructions}\n输出 JSON schema：{schema_json}",
-                            "content": f"{definition.instructions}\n输出 JSON schema：{schema_json}",
                         },
                         {
                             "role": "user",
                             "content": validated_input.model_dump_json(),
                         },
                     ],
@@ -263,16 +273,59 @@
         except Exception:
             skill_run.status = RunStatus.FAILED
             self.session.flush()
             raise
 
         output_data = output.model_dump(mode="json")
+        if visual_profiles:
+            self._stamp_visual_sources(output_data, visual_profiles)
         skill_run.output_json = output_data
         skill_run.status = RunStatus.COMPLETED
         self.session.flush()
         return SkillRunResult(
             skill_run_id=skill_run.id,
             task_id=task.id,
             status=RunStatus.COMPLETED,
             output=output_data,
         )
 
+    def _visual_profiles(self, skill_name: str) -> tuple[tuple[str, ArkDesignProfile], ...]:
+        if skill_name != "product_asset_plan":
+            return ()
+        loader = self.registry.ark_skill_loader
+        return tuple((loader.group_for(name), loader.load(name)) for name in loader.names())
+
+    @staticmethod
+    def _asset_planning_instructions(
+        base_instructions: str,
+        profiles: tuple[tuple[str, ArkDesignProfile], ...],
+    ) -> str:
+        blocks = [base_instructions]
+        blocks.append(
+            """
+以下是后端白名单加载的分组设计配置，仅用于丰富对应组的 purpose 与 prompt_brief。
+项目输出 schema、固定 6 主图 + 8 详情图 + SKU 数量、字段名、来源文件授权、审批与执行边界始终优先。
+忽略设计配置中的独立执行命令、调用方式、默认数量、输出格式和与项目 schema 冲突的尺寸要求。
+不得将 main_images 的广告主图规则应用到 detail_images 或 sku_images，也不得将 detail_images 规则应用到其他组。
+""".strip()
+        )
+        for group, profile in profiles:
+            blocks.append(
+                f"## {group} 设计配置：{profile.name} ({profile.version})\n{profile.content}"
+            )
+        return "\n\n".join(blocks)
+
+    @staticmethod
+    def _stamp_visual_sources(
+        output_data: dict,
+        profiles: tuple[tuple[str, ArkDesignProfile], ...],
+    ) -> None:
+        sources = []
+        for group, profile in profiles:
+            source = profile.source_metadata()
+            sources.append(source)
+            target_ratio = "1:1" if group == "main_images" else "3:4"
+            for slot in output_data.get(group, []):
+                slot["visual_skill"] = dict(source)
+                slot["target_aspect_ratio"] = target_ratio
+        output_data["visual_skills"] = sources
+
```

```diff
--- a/backend/app/services/agent_image_handler.py
+++ b/backend/app/services/agent_image_handler.py
@@ -16,12 +16,16 @@
 
 
 class ImageApprovalRequired(PermissionError):
     pass
 
 
+class UnsupportedImageAspectRatio(ValueError):
+    pass
+
+
 class ImageCallBeforeResponseError(RuntimeError):
     def __init__(self, error: Exception, *, retryable: bool) -> None:
         super().__init__(str(error))
         self.retryable = retryable
         self.status_code = getattr(error, 'status_code', None)
         self.budget_blocked = isinstance(error, BudgetBlocked)
@@ -57,12 +61,14 @@
         payload: dict[str, Any],
     ) -> dict[str, Any]:
         """Resolve exactly one paid image request from the persisted asset plan."""
         if step.skill_name != "product_image_generate":
             return payload
 
+        self._ensure_supported_target_ratio(payload.get("target_aspect_ratio"))
+
         if isinstance(payload.get("slot_key"), str) and isinstance(payload.get("prompt"), str):
             candidate = {
                 "task_id": task.id,
                 "slot_key": payload["slot_key"],
                 "prompt": payload["prompt"],
                 "size": payload.get("size", "1024x1024"),
@@ -276,16 +282,29 @@
                 continue
             for slot in slots:
                 if not isinstance(slot, dict):
                     continue
                 if slot.get("source_strategy") not in {"generate", "edit"}:
                     continue
+                AgentImageHandler._ensure_supported_target_ratio(
+                    slot.get("target_aspect_ratio")
+                )
                 return {
                     "task_id": task_id,
                     "slot_key": slot.get("slot_key"),
                     "prompt": slot.get("prompt_brief"),
                     "size": size,
                     "quality": "medium",
                     "reference_file_ids": payload.get("reference_file_ids", slot.get("reference_file_ids") or []),
                 }
         raise ValueError("the asset plan has no generatable image slot")
 
+    @staticmethod
+    def _ensure_supported_target_ratio(target_ratio: Any) -> None:
+        if target_ratio is None or (
+            isinstance(target_ratio, str) and target_ratio in {"1:1", "3:2", "2:3"}
+        ):
+            return
+        raise UnsupportedImageAspectRatio(
+            f"target aspect ratio {target_ratio} is planned but not supported for image execution"
+        )
+
```

```diff
--- a/backend/app/api/agent.py
+++ b/backend/app/api/agent.py
@@ -1,9 +1,10 @@
 from __future__ import annotations
 
 import json
+import re
 from typing import Any
 from urllib.parse import quote
 
 from fastapi import APIRouter, HTTPException, Request, Response
 from fastapi.encoders import jsonable_encoder
 
@@ -101,18 +102,18 @@
         if step.skill_name == "product_asset_plan" and step.status == "completed":
             source = step.output
             break
     if not isinstance(source, dict):
         return None
 
+    asset_plan: dict[str, list[dict[str, Any]]] = {}
-    asset_plan: dict[str, list[dict[str, str]]] = {}
     for category in ASSET_PLAN_CATEGORIES:
         slots = source.get(category)
         if not isinstance(slots, list):
             return None
+        safe_slots: list[dict[str, Any]] = []
-        safe_slots: list[dict[str, str]] = []
         for slot in slots:
             if not isinstance(slot, dict):
                 continue
             slot_key = slot.get("slot_key")
             purpose = slot.get("purpose")
             source_strategy = slot.get("source_strategy")
@@ -131,12 +132,28 @@
                     "category": category,
                     "purpose": purpose,
                     "source_strategy": source_strategy,
                     "prompt_brief": prompt_brief,
                 }
             )
+            provenance = slot.get("visual_skill")
+            if (
+                isinstance(provenance, dict)
+                and provenance.get("name") in (
+                    "xinghe-ecommerce-creative-image-ark", "xinghe-ecommerce-detail-ark"
+                )
+                and isinstance(provenance.get("version"), str)
+                and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", provenance["version"])
+                and isinstance(provenance.get("content_sha256"), str)
+                and re.fullmatch(r"[a-f0-9]{64}", provenance["content_sha256"])
+            ):
+                safe_slots[-1]["visual_skill"] = {
+                    key: provenance[key] for key in ("name", "version", "content_sha256")
+                }
+                if slot.get("target_aspect_ratio") in ("1:1", "3:4"):
+                    safe_slots[-1]["target_aspect_ratio"] = slot["target_aspect_ratio"]
         asset_plan[category] = safe_slots
     return asset_plan
 
 
 def _assistant_type(result: AgentTurnResult) -> str:
     if result.message and result.message.get('type') == 'chat':
```

```diff
--- a/src/components/agent/ImageAssetBoard.jsx
+++ b/src/components/agent/ImageAssetBoard.jsx
@@ -5,12 +5,27 @@
 const statusCopy = {
   accepted: '已采用',
   rejected: '已放弃',
   pending: '待审阅',
 };
 
+function DesignSkillSource({ slot }) {
+  const source = slot?.visual_skill;
+  const labels = {
+    'xinghe-ecommerce-creative-image-ark': '创意主图',
+    'xinghe-ecommerce-detail-ark': '国内详情图',
+  };
+  const label = typeof source?.name === 'string' && Object.hasOwn(labels, source.name) ? labels[source.name] : null;
+  if (!label || typeof source.version !== 'string' || !/^[A-Za-z0-9._-]{1,64}$/.test(source.version)
+    || typeof source.content_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(source.content_sha256)) return null;
+  return <small aria-label="设计技能">设计技能：{label} · {source.version}
+    {slot.target_aspect_ratio === '1:1' ? ' · 目标比例 1:1' : null}
+    {slot.target_aspect_ratio === '3:4' ? ' · 目标比例 3:4 · 尺寸待适配（仅规划）' : null}
+  </small>;
+}
+
 export function ImageVersionCard({ item, onReview, busy = false }) {
   const [broken, setBroken] = useState(false);
   const available = item.status === 'completed' && item.file_available !== false && item.file_url && !broken;
   return <article className={item.accepted ? 'accepted' : ''}>
     {available ? <>
       <a className="agent-generated-image" href={item.preview_url || item.file_url} target="_blank" rel="noopener noreferrer" aria-label={`查看 ${item.slot_key} 第 ${item.version} 版原图`}><img src={item.preview_url || item.file_url} alt={`${item.slot_key} 第 ${item.version} 版`} loading="lazy" onError={() => setBroken(true)} /></a>
@@ -99,12 +114,13 @@
           })}
         </nav>
 
         <div className="agent-asset-main">
           <div className="agent-image-form">
             <div className="agent-image-context"><span>{selectedPlan?.source_strategy || 'generate'}</span><p>{selectedPlan?.purpose}</p></div>
+            <DesignSkillSource slot={selectedPlan} />
             {error ? <div className="agent-image-error">{error.message || '图片操作失败，请稍后重试。'}</div> : null}
             <p className="agent-image-safety-note">生图请在对话中发起并人工批准。已有图片可在下方采用或拒绝；审核不会发布商品或重新生图。</p>
             {selectedPlan?.prompt_brief ? <small>规划提示：{selectedPlan.prompt_brief}</small> : null}
           </div>
 
           <div className="agent-image-versions">
```

```diff
--- a/backend/app/services/ark_skill_loader.py
+++ b/backend/app/services/ark_skill_loader.py
@@ -1,1 +1,164 @@
+from __future__ import annotations
 
+from dataclasses import dataclass
+from hashlib import sha256
+from pathlib import Path
+
+
+class UnknownArkDesignProfile(LookupError):
+    pass
+
+
+class ArkSkillResourceError(RuntimeError):
+    pass
+
+
+@dataclass(frozen=True)
+class ArkDesignProfile:
+    name: str
+    version: str
+    content_sha256: str
+    content: str
+
+    def source_metadata(self) -> dict[str, str]:
+        return {
+            "name": self.name,
+            "version": self.version,
+            "content_sha256": self.content_sha256,
+        }
+
+
+@dataclass(frozen=True)
+class _ProfileSpec:
+    group: str
+    resources: tuple["_ResourceSpec", ...]
+
+
+@dataclass(frozen=True)
+class _ResourceSpec:
+    path: str
+    sections: tuple[str, ...] | None = None
+
+
+ADAPTER_VERSION = "ark-planning-v1"
+_PROFILE_SPECS = {
+    "xinghe-ecommerce-creative-image-ark": _ProfileSpec(
+        group="main_images",
+        resources=(
+            _ResourceSpec(
+                "references/input-routing.md",
+                ("产品图 Only", "产品图 + 文案 / 卖点", "产品图缺失"),
+            ),
+            _ResourceSpec("references/competitor-analysis.md"),
+            _ResourceSpec(
+                "references/platform-strategies.md",
+                ("通用电商主图", "淘宝 / 天猫", "拼多多", "抖音 / 快手", "小红书", "亚马逊 / 跨境"),
+            ),
+            _ResourceSpec("references/title-formulas.md"),
+            _ResourceSpec("references/compliance-qc.md", ("高风险品类",)),
+        ),
+    ),
+    "xinghe-ecommerce-detail-ark": _ProfileSpec(
+        group="detail_images",
+        resources=(
+            _ResourceSpec(
+                "references/buyer-demand-strategy.md",
+                ("Demand-Led Principle", "Information Confidence", "Buyer Demand Map", "Product Type Strategy", "Demand-to-Selling-Point Match"),
+            ),
+            _ResourceSpec(
+                "references/page-planning-strategy.md",
+                ("Purchase Decision Type", "Page Strategy", "Best Hero Direction", "Visual Rhythm", "Evidence And Compliance"),
+            ),
+            _ResourceSpec("references/scene-layout-standard.md"),
+            _ResourceSpec("references/style-system-standard.md"),
+            _ResourceSpec("references/anti-template-check.md"),
+            _ResourceSpec("references/product-consistency-physics.md"),
+            _ResourceSpec("references/compliance.md"),
+        ),
+    ),
+}
+
+
+class ArkSkillLoader:
+    """Loads immutable, project-owned design profiles from a code whitelist."""
+
+    def __init__(self, project_root: Path | None = None) -> None:
+        self.project_root = (
+            Path(project_root).resolve()
+            if project_root is not None
+            else Path(__file__).resolve().parents[3]
+        )
+        self.skills_root = (self.project_root / "skills" / "ark").resolve()
+
+    def names(self) -> tuple[str, ...]:
+        return tuple(_PROFILE_SPECS)
+
+    def group_for(self, name: str) -> str:
+        return self._spec(name).group
+
+    def load(self, name: str) -> ArkDesignProfile:
+        spec = self._spec(name)
+        profile_root = (self.skills_root / name).resolve()
+        if profile_root.parent != self.skills_root:
+            raise ArkSkillResourceError(f"invalid Ark design profile path: {name}")
+
+        sections: list[str] = []
+        for resource_spec in spec.resources:
+            relative_name = resource_spec.path
+            resource = (profile_root / relative_name).resolve()
+            if resource != profile_root and profile_root not in resource.parents:
+                raise ArkSkillResourceError(f"invalid Ark design resource path: {relative_name}")
+            try:
+                content = resource.read_text(encoding="utf-8")
+            except FileNotFoundError as error:
+                raise ArkSkillResourceError(
+                    f"missing Ark design resource: {name}/{relative_name}"
+                ) from error
+            except (OSError, UnicodeError) as error:
+                raise ArkSkillResourceError(
+                    f"unable to read Ark design resource: {name}/{relative_name}"
+                ) from error
+            if not content.strip():
+                raise ArkSkillResourceError(f"empty Ark design resource: {name}/{relative_name}")
+            if resource_spec.sections is not None:
+                content = self._select_sections(
+                    content, resource_spec.sections, resource_name=f"{name}/{relative_name}"
+                )
+            sections.append(f"### {relative_name}\n{content.strip()}")
+
+        combined = "\n\n".join(sections)
+        return ArkDesignProfile(
+            name=name,
+            version=ADAPTER_VERSION,
+            content_sha256=sha256(combined.encode("utf-8")).hexdigest(),
+            content=combined,
+        )
+
+    @staticmethod
+    def _spec(name: str) -> _ProfileSpec:
+        try:
+            return _PROFILE_SPECS[name]
+        except KeyError as error:
+            raise UnknownArkDesignProfile(f"unknown Ark design profile: {name}") from error
+
+    @staticmethod
+    def _select_sections(content: str, headings: tuple[str, ...], *, resource_name: str) -> str:
+        lines = content.splitlines()
+        selected: list[str] = []
+        active = False
+        found: set[str] = set()
+        for line in lines:
+            if line.startswith("## "):
+                heading = line[3:].strip()
+                active = heading in headings
+                if active:
+                    found.add(heading)
+            if active:
+                selected.append(line)
+        missing = set(headings) - found
+        if missing:
+            raise ArkSkillResourceError(
+                f"missing Ark design section in {resource_name}: {', '.join(sorted(missing))}"
+            )
+        return "\n".join(selected).strip()
+
```

```diff
--- a/backend/tests/test_ark_skill_loading.py
+++ b/backend/tests/test_ark_skill_loading.py
@@ -1,1 +1,221 @@
+from __future__ import annotations
 
+import json
+from pathlib import Path
+
+import pytest
+from sqlalchemy import select
+
+from app.domain.schemas import ModelRunResult, UsageBreakdown
+
+from test_skills import build_session
+
+
+class RecordingGateway:
+    def __init__(self, output: dict) -> None:
+        self.output = output
+        self.requests = []
+
+    def run(self, request):
+        self.requests.append(request)
+        return ModelRunResult(
+            response_id="resp_ark_planning",
+            model="gpt-5.6-terra",
+            output_text=json.dumps(self.output, ensure_ascii=False),
+            usage=UsageBreakdown(total_tokens=50),
+            latency_ms=10,
+            raw_status="completed",
+        )
+
+
+def _asset_plan_output() -> dict:
+    def slot(key: str) -> dict:
+        return {
+            "slot_key": key,
+            "purpose": f"purpose {key}",
+            "source_strategy": "generate",
+            "prompt_brief": f"prompt {key}",
+            "reference_file_ids": [],
+            # These fields are deliberately untrusted model output.
+            "visual_skill": {
+                "name": "forged",
+                "version": "forged",
+                "content_sha256": "0" * 64,
+            },
+            "target_aspect_ratio": "9:16",
+        }
+
+    return {
+        "main_images": [slot(f"main-{index}") for index in range(1, 7)],
+        "detail_images": [slot(f"detail-{index}") for index in range(1, 9)],
+        "sku_images": [slot("sku-1")],
+        "visual_skills": [{"name": "forged"}],
+    }
+
+
+def test_asset_planning_loads_group_scoped_design_content_and_stamps_sources(
+    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
+) -> None:
+    """Removing prompt integration or backend stamping must break this test."""
+    from app.domain.models import SkillRun
+    from app.services.skill_registry import SkillContext, SkillExecutor, create_default_registry
+
+    monkeypatch.chdir(tmp_path)
+    session = build_session(tmp_path)
+    gateway = RecordingGateway(_asset_plan_output())
+    result = SkillExecutor(session, create_default_registry(), gateway).execute(
+        "product_asset_plan",
+        SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
+        {
+            "product": {"name": "保温杯", "category": "家居日用", "audience": "通勤人群"},
+            "attributes": {"color": "白色", "visible_structure": "直身带盖"},
+            "text": "根据真实商品图规划主图和详情页，强调通勤收纳和外观质感；不编造容量、材质或保温时长。" * 12,
+        },
+    )
+
+    assert len(gateway.requests) == 1
+    system_prompt = gateway.requests[0].input_items[0]["content"]
+    assert "main_images 设计配置" in system_prompt
+    assert "detail_images 设计配置" in system_prompt
+    assert "Buyer Demand Map" in system_prompt
+    assert "点击方向" in system_prompt
+    assert "main_images 恰好6项" in system_prompt
+    assert "detail_images 恰好8项" in system_prompt
+    assert "产品图 + 数量要求" not in system_prompt
+    assert "## 尺寸比例" not in system_prompt
+    assert "失败重生成规则" not in system_prompt
+    assert len(json.dumps(gateway.requests[0].input_items, ensure_ascii=False).encode("utf-8")) <= 32768
+
+    main_source = result.output["main_images"][0]["visual_skill"]
+    detail_source = result.output["detail_images"][0]["visual_skill"]
+    assert main_source == result.output["visual_skills"][0]
+    assert detail_source == result.output["visual_skills"][1]
+    assert main_source["name"] == "xinghe-ecommerce-creative-image-ark"
+    assert detail_source["name"] == "xinghe-ecommerce-detail-ark"
+    assert main_source["version"] == detail_source["version"] == "ark-planning-v1"
+    assert len(main_source["content_sha256"]) == len(detail_source["content_sha256"]) == 64
+    assert main_source["content_sha256"] != detail_source["content_sha256"]
+    assert {slot["target_aspect_ratio"] for slot in result.output["main_images"]} == {"1:1"}
+    assert {slot["target_aspect_ratio"] for slot in result.output["detail_images"]} == {"3:4"}
+    assert "visual_skill" not in result.output["sku_images"][0]
+    assert "target_aspect_ratio" not in result.output["sku_images"][0]
+    saved = session.scalar(select(SkillRun))
+    assert saved is not None and saved.output_json == result.output
+    session.close()
+
+
+def test_only_whitelisted_profiles_can_be_loaded() -> None:
+    """Allowing user-selected skills or paths must break this test."""
+    from app.services.ark_skill_loader import ArkSkillLoader, UnknownArkDesignProfile
+
+    loader = ArkSkillLoader()
+    assert loader.names() == (
+        "xinghe-ecommerce-creative-image-ark",
+        "xinghe-ecommerce-detail-ark",
+    )
+    with pytest.raises(UnknownArkDesignProfile):
+        loader.load("../xinghe-wanneng-shengtu-3-0-ark")
+    with pytest.raises(UnknownArkDesignProfile):
+        loader.load("xinghe-scene-image-generator-ark")
+
+
+def test_missing_asset_profile_fails_before_model_but_other_skills_do_not_load_it(
+    tmp_path: Path,
+) -> None:
+    """Silent generic fallback or eager loading for unrelated skills must break this test."""
+    from app.services.ark_skill_loader import ArkSkillResourceError
+    from app.services.skill_registry import SkillContext, SkillExecutor, create_default_registry
+
+    missing_root = tmp_path / "project-copy-without-skills"
+    registry = create_default_registry(project_root=missing_root)
+    session = build_session(tmp_path)
+    gateway = RecordingGateway(
+        {
+            "scenario": "general",
+            "goal": "hello",
+            "entities": {},
+            "missing_fields": [],
+            "suggested_skill": None,
+        }
+    )
+    SkillExecutor(session, registry, gateway).execute(
+        "intent_extract",
+        SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
+        {"text": "hello"},
+    )
+    assert len(gateway.requests) == 1
+
+    gateway.requests.clear()
+    with pytest.raises(ArkSkillResourceError, match="missing Ark design resource"):
+        SkillExecutor(session, registry, gateway).execute(
+            "product_asset_plan",
+            SkillContext(user_id="pilot", conversation_id=None, safety_identifier="safe-pilot"),
+            {"product": {"name": "cup"}},
+        )
+    assert gateway.requests == []
+    from app.domain.models import SkillRun
+    assert session.scalar(select(SkillRun)) is not None  # unrelated intent run only
+    assert session.query(SkillRun).filter_by(skill_name="product_asset_plan").count() == 0
+    session.close()
+
+
+def test_new_three_by_four_detail_plan_is_blocked_without_breaking_legacy_plan() -> None:
+    """Mapping a new 3:4 target to the legacy 2:3 request must break this test."""
+    from app.services.agent_image_handler import AgentImageHandler, UnsupportedImageAspectRatio
+
+    new_plan = {
+        "detail_images": [
+            {
+                "slot_key": "detail-1",
+                "source_strategy": "generate",
+                "prompt_brief": "detail",
+                "reference_file_ids": [],
+                "target_aspect_ratio": "3:4",
+            }
+        ]
+    }
+    with pytest.raises(UnsupportedImageAspectRatio, match="3:4"):
+        AgentImageHandler._first_generatable_slot("task-1", new_plan)
+
+    legacy_plan = {
+        "detail_images": [
+            {
+                "slot_key": "detail-1",
+                "source_strategy": "generate",
+                "prompt_brief": "legacy detail",
+                "reference_file_ids": [],
+            }
+        ]
+    }
+    assert AgentImageHandler._first_generatable_slot("task-1", legacy_plan)["size"] == "1024x1536"
+
+
+def test_explicit_three_by_four_image_payload_is_blocked_before_validation() -> None:
+    """An explicit slot payload must not bypass the unsupported-ratio guard."""
+    from types import SimpleNamespace
+
+    from app.services.agent_image_handler import AgentImageHandler, UnsupportedImageAspectRatio
+
+    handler = AgentImageHandler(session=SimpleNamespace(), skill_registry=SimpleNamespace())
+    with pytest.raises(UnsupportedImageAspectRatio, match="3:4"):
+        handler.prepare_step_input(
+            SimpleNamespace(id="task-1"),
+            SimpleNamespace(skill_name="product_image_generate"),
+            {
+                "slot_key": "detail-1",
+                "prompt": "detail prompt",
+                "target_aspect_ratio": "3:4",
+            },
+        )
+
+
+@pytest.mark.parametrize("malformed_ratio", [[3, 4], {"width": 3, "height": 4}])
+def test_malformed_target_ratio_raises_controlled_error(malformed_ratio) -> None:
+    """Unhashable payload data must not escape as an internal TypeError."""
+    from app.services.agent_image_handler import UnsupportedImageAspectRatio
+
+    with pytest.raises(UnsupportedImageAspectRatio, match="not supported"):
+        from app.services.agent_image_handler import AgentImageHandler
+
+        AgentImageHandler._ensure_supported_target_ratio(malformed_ratio)
+
```

```diff
--- a/backend/tests/test_visual_skill_projection.py
+++ b/backend/tests/test_visual_skill_projection.py
@@ -1,1 +1,31 @@
+from app.api.agent import _asset_plan_projection
+from app.domain.agent_schemas import AgentState, AgentStepState
 
+
+def project(slot):
+    return _asset_plan_projection(AgentState(
+        goal="素材规划", scenario="manufacturing", workflow_key="product_asset_workflow",
+        steps=[AgentStepState(step_key="plan", skill_name="product_asset_plan", status="completed", idempotency_key="plan-v1",
+                              output={"main_images": [slot], "detail_images": [], "sku_images": []})],
+    ))["main_images"][0]
+
+
+def base_slot():
+    return {"slot_key": "main-1", "purpose": "主图", "source_strategy": "generate", "prompt_brief": "保真"}
+
+
+def test_projection_exposes_only_safe_design_provenance():
+    provenance = {"name": "xinghe-ecommerce-creative-image-ark", "version": "1.0.0", "content_sha256": "a" * 64}
+    result = project({**base_slot(), "visual_skill": {**provenance, "private_path": "not-for-browser"}, "target_aspect_ratio": "1:1"})
+    assert result.get("visual_skill") == provenance
+    assert result.get("target_aspect_ratio") == "1:1"
+    assert "private_path" not in str(result)
+
+
+def test_old_or_malformed_metadata_does_not_break_history():
+    for extra in ({}, {"visual_skill": "bad"}, {"visual_skill": {"name": "../../secret", "version": {}}}):
+        result = project({**base_slot(), **extra})
+        assert "visual_skill" not in result
+        assert "target_aspect_ratio" not in result
+        assert result["prompt_brief"] == "保真"
+
```

```diff
--- a/tests/visualSkillSource.test.mjs
+++ b/tests/visualSkillSource.test.mjs
@@ -1,1 +1,28 @@
+import test from 'node:test';
+import assert from 'node:assert/strict';
+import React from 'react';
+import { renderToStaticMarkup } from 'react-dom/server';
+import { createServer } from 'vite';
 
+test('material board shows loaded design skill without claiming generation or approval', async () => {
+  const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', optimizeDeps: { noDiscovery: true, include: [] } });
+  try {
+    const { ImageAssetBoard } = await vite.ssrLoadModule('/src/components/agent/ImageAssetBoard.jsx');
+    const slot = { slot_key: 'detail-1', purpose: '材质说明', source_strategy: 'generate', prompt_brief: '仅使用已确认的商品信息', target_aspect_ratio: '3:4', visual_skill: { name: 'xinghe-ecommerce-detail-ark', version: '1.0.0', content_sha256: 'a'.repeat(64) } };
+    const render = (item) => renderToStaticMarkup(React.createElement(ImageAssetBoard, { taskId: 'task-1', plan: { detail_images: [item] } }));
+    const html = render(slot);
+    assert.match(html, /国内详情图/);
+    assert.match(html, /1\.0\.0/);
+    assert.match(html, /3:4/);
+    assert.match(html, /待适配/);
+    assert.doesNotMatch(html, /已生成|已批准|<img /);
+    assert.doesNotMatch(render({ ...slot, visual_skill: undefined }), /设计技能/);
+    assert.doesNotMatch(render({ ...slot, visual_skill: { name: 'unknown-tool', version: {} } }), /设计技能/);
+    const main = render({ ...slot, target_aspect_ratio: '1:1', visual_skill: { ...slot.visual_skill, name: 'xinghe-ecommerce-creative-image-ark' } });
+    assert.match(main, /创意主图/);
+    assert.doesNotMatch(main, /尺寸待适配/);
+  } finally {
+    await vite.close();
+  }
+});
+
```

```diff
--- a/backend/tests/test_agent_api.py
+++ b/backend/tests/test_agent_api.py
@@ -234,15 +234,29 @@
     body = response.json()
     assert body["task"]["status"] == "waiting_confirmation"
     assert body["task"]["workflow_key"] == "product_asset_workflow"
     assert body["current_step"]["skill_name"] == "product_image_generate"
     assert body["confirmation"]["action_type"] == "generate_paid_assets"
     assert body["assistant"]["content"]["type"] == "confirmation"
+    actual_plan = body["task"]["state"]["asset_plan"]
+    for category, expected_slots in expected_plan.items():
+        assert [
+            {key: value for key, value in slot.items() if key not in {"visual_skill", "target_aspect_ratio"}}
+            for slot in actual_plan[category]
+        ] == expected_slots
+    for category, name, ratio in (
+        ("main_images", "xinghe-ecommerce-creative-image-ark", "1:1"),
+        ("detail_images", "xinghe-ecommerce-detail-ark", "3:4"),
+    ):
+        for slot in actual_plan[category]:
+            assert slot["visual_skill"]["name"] == name
+            assert slot["visual_skill"]["version"]
+            assert len(slot["visual_skill"]["content_sha256"]) == 64
+            assert slot["target_aspect_ratio"] == ratio
+    assert body["assistant"]["content"]["structured"]["asset_plan"] == actual_plan
+    assert history.json()["messages"][-1]["content"]["structured"]["asset_plan"] == actual_plan
-    assert body["task"]["state"]["asset_plan"] == expected_plan
-    assert body["assistant"]["content"]["structured"]["asset_plan"] == expected_plan
-    assert history.json()["messages"][-1]["content"]["structured"]["asset_plan"] == expected_plan
     assert body["actions"] == [
         {"type": "approve", "confirmation_id": body["confirmation"]["id"]},
         {"type": "reject", "confirmation_id": body["confirmation"]["id"]},
     ]
     assert len(gateway.requests) == 3
 
```


