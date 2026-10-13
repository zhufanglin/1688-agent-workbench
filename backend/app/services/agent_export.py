from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from typing import Any, Iterator


STEP_LABELS = {
    "intent-extract": "识别需求",
    "prepare-product-data": "整理商品资料",
    "compare-suppliers": "对比供应商",
    "prepare-purchase-list": "编制采购清单",
    "diagnose-store": "店铺诊断",
    "prepare-listing-draft": "生成详情文案",
    "plan-product-assets": "规划素材",
    "generate-product-image": "生成商品图片",
}

EXPORT_FORMATS = ("md", "markdown", "json", "csv")
EXTENSIONS = {"md": "md", "markdown": "md", "json": "json", "csv": "csv"}
MEDIA_TYPES = {
    "md": "text/markdown; charset=utf-8",
    "markdown": "text/markdown; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
}


def step_label(step_key: str) -> str:
    return STEP_LABELS.get(step_key, step_key)


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def to_iso(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def _stringify(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "是" if value else "否"
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _flatten_outputs(
    output: dict[str, Any],
    *,
    prefix: str = "",
    max_depth: int = 3,
) -> Iterator[tuple[str, str]]:
    """Yield (field_path, scalar_value) pairs from a structured step output."""
    if max_depth < 0:
        return
    for key, value in output.items():
        field = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from _flatten_outputs(value, prefix=field, max_depth=max_depth - 1)
        elif isinstance(value, list):
            if value and all(isinstance(item, dict) for item in value):
                for index, item in enumerate(value, start=1):
                    yield from _flatten_outputs(
                        item,
                        prefix=f"{field}[{index}]",
                        max_depth=max_depth - 1,
                    )
            else:
                yield field, _stringify(value)
        else:
            yield field, _stringify(value)


def build_export_payload(
    task: Any,
    summary: str,
    *,
    source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the user-facing export payload (JSON-safe, allow-listed)."""
    source = source if isinstance(source, dict) else {}
    step_rows: list[dict[str, Any]] = []
    for item in source.get("steps") or []:
        if not isinstance(item, dict) or not item.get("step_key"):
            continue
        step_rows.append(
            {
                "step_key": item["step_key"],
                "skill_name": item.get("skill_name", ""),
                "label": step_label(item["step_key"]),
                "status": item.get("status", ""),
                "output": item.get("output") or {},
            }
        )
    status = task.status
    return {
        "title": task.title,
        "task_id": task.id,
        "conversation_id": task.conversation_id,
        "status": status.value if hasattr(status, "value") else status,
        "workflow_key": source.get("workflow_key"),
        "goal": source.get("goal"),
        "created_at": to_iso(task.created_at),
        "exported_at": iso_now(),
        "summary": summary or "",
        "steps": step_rows,
    }


def render_markdown(payload: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"# {payload['title'] or 'Agent 任务结果'}")
    lines.append("")
    meta: list[tuple[str, str]] = [
        ("任务 ID", payload.get("task_id") or ""),
        ("会话 ID", payload.get("conversation_id") or ""),
        ("任务状态", payload.get("status") or ""),
        ("工作流", payload.get("workflow_key") or ""),
        ("导出时间", payload.get("exported_at") or ""),
    ]
    for label, value in meta:
        if value:
            lines.append(f"- {label}：{value}")
    lines.append("")
    if payload.get("summary"):
        lines.append("## 结果说明")
        lines.append("")
        lines.append(payload["summary"])
        lines.append("")
    steps = payload.get("steps") or []
    if steps:
        lines.append("## 执行步骤")
        lines.append("")
        for index, step in enumerate(steps, start=1):
            lines.append(
                f"{index}. **{step.get('label') or step.get('step_key')}**"
                f"（{step.get('status') or ''}）"
            )
            output = step.get("output") or {}
            if output:
                lines.append("")
                lines.append("```json")
                lines.append(json.dumps(output, ensure_ascii=False, indent=2))
                lines.append("```")
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_csv(payload: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["任务", payload.get("title") or ""])
    writer.writerow(["任务 ID", payload.get("task_id") or ""])
    writer.writerow(["导出时间", payload.get("exported_at") or ""])
    if payload.get("summary"):
        writer.writerow(["结果说明", payload.get("summary") or ""])
    writer.writerow([])
    writer.writerow(["步骤", "步骤状态", "字段", "值"])
    for step in payload.get("steps") or []:
        label = step.get("label") or step.get("step_key")
        status = step.get("status") or ""
        output = step.get("output") or {}
        flattened = list(_flatten_outputs(output))
        if not flattened:
            writer.writerow([label, status, "", ""])
            continue
        for field, value in flattened:
            writer.writerow([label, status, field, value])
    return buffer.getvalue()


def render_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def render_export(
    task: Any,
    summary: str,
    *,
    source: dict[str, Any] | None,
    fmt: str,
) -> tuple[str, str]:
    """Render file content for a format; returns (content_text, extension)."""
    if fmt not in EXPORT_FORMATS:
        raise ValueError(f"unsupported export format: {fmt}")
    payload = build_export_payload(task, summary, source=source)
    if fmt in {"md", "markdown"}:
        return render_markdown(payload), "md"
    if fmt == "csv":
        return render_csv(payload), "csv"
    return render_json(payload), "json"


def suggested_filename(task: Any, fmt: str, task_id_prefix: int = 6) -> str:
    extension = EXTENSIONS.get(fmt, "txt")
    slug = "".join(
        char if char.isalnum() or char in "-_" else " " for char in (task.title or "")
    )
    slug = " ".join(slug.split()) or "agent-result"
    return f"{slug}-{task.id[:task_id_prefix]}.{extension}"
